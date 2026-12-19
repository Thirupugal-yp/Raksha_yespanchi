# Part of Gateway browser_ai_proxy — do not import directly.

#!/usr/bin/env python3
"""
Gateway Browser AI Live Proxy Interceptor & DLP Guardrail Addon for mitmproxy.

Features:
- Real-time target domain fetching from Gateway backend (/api/browser-ai/targets)
- Real-time DLP guard rule fetching from Gateway backend (/api/browser-ai/rules)
- File upload detection and blocking
- WebSocket prompt interception
- SSE stream response injection for ChatGPT blocked prompts
- Telemetry and noise filtering
- Sends intercepted prompts to /api/browser-ai/intercept
"""

import base64
import html
import io
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from mitmproxy import http

# ─────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────

def _load_dotenv() -> None:
	d = os.path.abspath(os.getcwd())
	for _ in range(6):
		env_file = os.path.join(d, ".env")
		if os.path.isfile(env_file):
			try:
				with open(env_file, "r", encoding="utf-8-sig") as f:
					for line in f:
						line = line.strip()
						if not line or line.startswith("#") or "=" not in line:
							continue
						k, v = line.split("=", 1)
						k, v = k.strip(), v.strip().strip("'\"")
						if k and k not in os.environ:
							os.environ[k] = v
				break
			except Exception:
				pass
		parent = os.path.dirname(d)
		if parent == d:
			break
		d = parent

_load_dotenv()

def _env(*names: str, default: str = "") -> str:
	"""Prefer GATEWAY_* then legacy GATEWAY_* / alternate keys."""
	for name in names:
		val = (os.getenv(name) or "").strip()
		if val:
			return val
	return default


# Backend URL — strictly from env (.env). Never hardcode hosts, ports, or domains.
_env_backend = _env("SERVER_DOMAIN", "GATEWAY_BACKEND_URL").rstrip("/")
if not _env_backend:
	_env_host = _env("APP_HOST", "CONTAINER_NAME", "HOST")
	_env_port = _env("APP_PORT", "PORT")
	if _env_host and _env_port:
		_env_backend = f"http://{_env_host}:{_env_port}"
	elif _env_port:
		_env_backend = f"http://127.0.0.1:{_env_port}"
	elif _env_host:
		_env_backend = f"http://{_env_host}"
	else:
		_env_backend = ""

_cfg_secret = ""
try:
	from agent_config import load_runtime_config
	_runtime_cfg = load_runtime_config()
	if not _cfg_secret:
		_cfg_secret = str(_runtime_cfg.get("guard_secret") or "").strip()
	if not _env_backend:
		_env_backend = str(_runtime_cfg.get("backend_url") or "").strip().rstrip("/")
except Exception:
	pass

for cand in (
	os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "config", "gateway_guard_config.json"),
	os.path.join(os.getcwd(), "gateway_guard_config.json"),
	os.path.join(os.getcwd(), "config", "gateway_guard_config.json"),
	os.path.expandvars(r"%LOCALAPPDATA%\Gateway\Guard\gateway_guard_config.json"),
	os.path.expandvars(r"%LOCALAPPDATA%\Programs\YP Raksha\gateway_guard_config.json"),
):
	if os.path.isfile(cand):
		try:
			import json
			with open(cand, "r", encoding="utf-8") as f_cfg:
				_cfg_data = json.load(f_cfg)
				if not _env_backend:
					_env_backend = str(_cfg_data.get("backend_url") or "").strip().rstrip("/")
				if not _cfg_secret:
					_cfg_secret = str(_cfg_data.get("guard_secret") or "").strip()
				if _env_backend and _cfg_secret:
					break
		except Exception:
			pass

if not _env_backend:
	_env_backend = (os.environ.get("GATEWAY_BACKEND_URL") or os.environ.get("SERVER_DOMAIN") or "").strip().rstrip("/")
if not _env_backend:
	# Never hardcode a machine URL — set SERVER_DOMAIN / GATEWAY_BACKEND_URL in .env
	# (sync_config_from_env.py) or backend_url in gateway_guard_config.json.
	print(
		"[Gateway Proxy ERROR] GATEWAY_BACKEND_URL / SERVER_DOMAIN missing — "
		"set it in .env (no hardcoded localhost fallback).",
		flush=True,
	)
	_env_backend = ""

GATEWAY_BACKEND_URL = _env_backend
if GATEWAY_BACKEND_URL and not GATEWAY_BACKEND_URL.startswith("http://") and not GATEWAY_BACKEND_URL.startswith("https://"):
	GATEWAY_BACKEND_URL = f"http://{GATEWAY_BACKEND_URL}"
GATEWAY_GUARD_SECRET = _env("GATEWAY_GUARD_SECRET", "")
if not GATEWAY_GUARD_SECRET:
	GATEWAY_GUARD_SECRET = (os.environ.get("GATEWAY_GUARD_SECRET") or _cfg_secret or "").strip()
if GATEWAY_GUARD_SECRET and "GATEWAY_GUARD_SECRET" not in os.environ:
	os.environ["GATEWAY_GUARD_SECRET"] = GATEWAY_GUARD_SECRET


GATEWAY_AGENT_ID = _env("GATEWAY_AGENT_ID")
GATEWAY_AGENT_HOSTNAME = _env("GATEWAY_AGENT_HOSTNAME")
GATEWAY_AGENT_TYPE = _env("GATEWAY_AGENT_TYPE").lower()


def _live_agent_id() -> str:
	# Prefer env at call time — mitm may import this module before gateway_agent sets GATEWAY_AGENT_ID.
	return (os.getenv("GATEWAY_AGENT_ID") or GATEWAY_AGENT_ID or "").strip()


def _backend_headers(extra: dict | None = None) -> dict:
	headers = {"Accept": "application/json"}
	if GATEWAY_GUARD_SECRET:
		headers["X-Gateway-Guard-Key"] = GATEWAY_GUARD_SECRET
	aid = _live_agent_id()
	if aid:
		headers["X-Gateway-Agent-Id"] = aid
	if extra:
		headers.update(extra)
	return headers
GATEWAY_SERVER_MODE = _env("GATEWAY_SERVER_MODE").lower() in (
    "1", "true", "yes", "on", "server", "network",
)
if GATEWAY_AGENT_TYPE in ("server", "gateway", "corp", "shared"):
    GATEWAY_AGENT_TYPE = "network"
if not GATEWAY_AGENT_TYPE:
    GATEWAY_AGENT_TYPE = "network" if GATEWAY_SERVER_MODE else "endpoint"
if GATEWAY_AGENT_TYPE not in ("endpoint", "network"):
    GATEWAY_AGENT_TYPE = "endpoint"

# Stable network-proxy identity when Docker does not set GATEWAY_AGENT_ID / GATEWAY_AGENT_ID.
if not GATEWAY_AGENT_ID and (GATEWAY_SERVER_MODE or GATEWAY_AGENT_TYPE == "network"):
    import socket as _socket
    GATEWAY_AGENT_ID = os.getenv("HOSTNAME") or _socket.gethostname() or "network-proxy"
    GATEWAY_AGENT_ID = f"network-{GATEWAY_AGENT_ID}".replace(" ", "-").lower()[:120]
if not GATEWAY_AGENT_HOSTNAME and (GATEWAY_SERVER_MODE or GATEWAY_AGENT_TYPE == "network"):
    import socket as _socket
    GATEWAY_AGENT_HOSTNAME = os.getenv("HOSTNAME") or _socket.gethostname() or "network-proxy"


def _agent_wire_fields() -> dict:
    return {
        "agent_id": GATEWAY_AGENT_ID,
        "agent_hostname": GATEWAY_AGENT_HOSTNAME,
        "agent_type": GATEWAY_AGENT_TYPE,
    }


def _agent_governance_qs() -> str:
    """Identity query for Common vs user-assigned Target/Rules/Controls."""
    username = (os.getenv("USERNAME") or os.getenv("USER") or "").strip()
    email = (
        os.getenv("GATEWAY_AGENT_EMAIL")
        or os.getenv("USERPRINCIPALNAME")
        or ""
    ).strip()
    upn = (os.getenv("USERPRINCIPALNAME") or email or "").strip()
    # Best-effort UPN on Windows domain laptops (proxy process).
    if not upn and os.name == "nt":
        try:
            import subprocess

            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            p = subprocess.run(
                ["whoami", "/upn"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=2,
                check=False,
                creationflags=flags,
            )
            if p.returncode == 0 and "@" in (p.stdout or ""):
                upn = p.stdout.strip()
                if not email:
                    email = upn
        except Exception:
            pass
    if username.lower() in ("system", "local service", "network service"):
        # Proxy under SYSTEM cannot match a dashboard user — leave username empty
        # so backend can resolve from registered agent_id heartbeat instead.
        username = ""
    q: dict[str, str] = {"for": "agent"}
    aid = _live_agent_id()
    if aid:
        q["agent_id"] = aid
    if email:
        q["email"] = email
    if username:
        q["username"] = username
    if upn:
        q["upn"] = upn
    return urllib.parse.urlencode(q)


def _agent_metadata_fields() -> dict:
    meta = {
        "agent_id": GATEWAY_AGENT_ID,
        "agent_hostname": GATEWAY_AGENT_HOSTNAME,
        "agent_type": GATEWAY_AGENT_TYPE,
    }
    user_domain = os.getenv("USERDOMAIN", "").strip()
    username = os.getenv("USERNAME", "").strip()
    if user_domain:
        meta["ad_domain"] = user_domain
        meta["domain_user"] = f"{user_domain}\\{username}" if username else user_domain
    return meta


def _network_proxy_heartbeat_loop() -> None:
    """Register the shared/server proxy on the same Agents dashboard as laptop Guards.

    Opt-in only: set GATEWAY_NETWORK_AGENT_REGISTER=1 (or GATEWAY_*). Laptop Guard EXE never hits this
    path. Default off so corp-network-proxy does not keep reappearing for laptop-only setups.
    """
    if _env("GATEWAY_NETWORK_AGENT_REGISTER").lower() not in ("1", "true", "yes", "on"):
        return
    if not (GATEWAY_SERVER_MODE or GATEWAY_AGENT_TYPE == "network"):
        return
    if not GATEWAY_BACKEND_URL or not GATEWAY_AGENT_ID:
        return
    import socket as _socket

    while True:
        try:
            payload = {
                "id": GATEWAY_AGENT_ID,
                "hostname": GATEWAY_AGENT_HOSTNAME or _socket.gethostname(),
                "username": "network-proxy",
                "ip_address": "",
                "os_version": "network-proxy",
                "agent_version": "mitm-addon",
                "agent_type": "network",
                "health_status": "ok",
                "health_detail": "shared network proxy",
                "status": "active",
            }
            req = urllib.request.Request(
                f"{GATEWAY_BACKEND_URL.rstrip('/')}/api/browser-ai/agents/heartbeat",
                data=json.dumps(payload).encode("utf-8"),
                headers=_backend_headers({"Content-Type": "application/json"}),
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                resp.read()
        except Exception as e:
            print(f"[Gateway Proxy WARNING] network heartbeat failed: {e}")
        time.sleep(30)


threading.Thread(target=_network_proxy_heartbeat_loop, daemon=True).start()

# Admin Monitor/Block toggles must feel instant.
# Background refresh uses a fixed 1s poll; rules refresh is coarser in the loop.
# Keep Target/rules pulls short — backend must not stall MitM. Stale cache stays valid.
_BACKEND_FETCH_TIMEOUT = 8
_targets_refresh_lock = threading.Lock()
_targets_refresh_inflight = False
_rules_refresh_lock = threading.Lock()
_rules_refresh_inflight = False
_controls_refresh_lock = threading.Lock()
_controls_refresh_inflight = False
_controls_tried_at = 0.0

# No seeded domains — only admin Targets.
DEFAULT_TARGET_DOMAINS: dict = {}

# Generic upload path tokens — any admin-added domain, not a product list.
UPLOAD_ENDPOINTS = [
    "/files", "/file/", "/upload", "/uploads", "/attachment", "/attachments",
    "/v1/files", "/api/upload", "/file-upload", "/fileupload", "/process_upload",
    "/upload/", "/media/upload", "/resumable", "/filepush", "/pushfile",
    "/convert_document", "/upload_document", "/api/attachments",
    "/rest/uploads", "/file/upload",
    # Mistral / tRPC / generic RPC file uploads
    "/api/trpc/file.uploadFile", "/api/trpc/file.upload", "file.uploadFile", "file.upload",
    "/file.upload", "/file.uploadFile", "/file.initUpload", "/file.uploadAttachment",
    # Claude / Anthropic / Gemini / DeepSeek / Perplexity / Copilot / generic AIs
    "/api/files", "/api/file", "/api/v1/files", "/v1/file",
    "/document", "/documents", "/doc/upload", "/media/files",
    "/asset", "/assets", "/blob", "/blobs", "/content/upload",
    "/storage/upload", "/s3/upload", "/presigned", "/multipart",
    "/voice", "/audio/upload", "/speech", "/transcribe",
]

_GENERIC_UPLOAD_PATH_MARKERS = (
    "/upload", "/uploads", "/files", "/file/", "/file-", "/attachment", "/attachments",
    "/media/upload", "/convert_document", "/filepush",
    "/process_upload", "/file-upload", "/fileupload", "/resumable",
    "/api/files", "/api/file", "/document", "/documents",
    "/asset", "/assets", "/blob", "/blobs", "/presigned",
    "/storage", "/import", "/import_file", "/fife",
    "/voice", "/audio/upload", "/speech", "/transcribe",
    "file.upload", "file.uploadfile", "uploadfile", "/file.",
)

# Binary / document content-types used for local file attachments
UPLOAD_CONTENT_TYPES = (
    "multipart/form-data",
    "application/octet-stream",
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument",
    "application/vnd.ms-",
    "application/vnd.",
    "text/csv",
    "text/tab-separated-values",
    "application/csv",
    "text/plain",
    "text/x-",
    "text/markdown",
    "text/xml",
    "text/html",
    "application/xml",
    "application/json",
    "application/ld+json",
    "application/x-ndjson",
    "application/sql",
    "application/javascript",
    "application/x-javascript",
    "application/rtf",
    "application/zip",
    "application/x-zip",
    "application/x-zip-compressed",
    "application/x-tar",
    "application/gzip",
    "application/x-gzip",
    "application/x-7z-compressed",
    "application/x-rar",
    "application/vnd.rar",
    "image/",
    "video/",
    "audio/",
)

# Paths to ignore (telemetry, analytics, pings, ChatGPT control-plane noise)
IGNORE_PATH_PATTERNS = [
    "/uc/", "/uc", "/web_push",
    "/ces/v1/t", "/ces/v1/rgstr", "/ces/v1", "/ces/", "/ces", "/telemetry", "/analytics", "/segment",
    "/log", "/ping", "/tracking", "/monitoring",
    # Web-app JS error reports (Gemini /_/BardChatUi/jserror) — stack traces, never prompts
    "/jserror", "/cspreport",
    "/metrics", "/web-reports", "/title", "/rgstr", "/beacon", "/health",
    # ChatGPT / OpenAI non-prompt API calls
    "/sentinel/", "/conversation/init", "/generate_autocompletions",
    "/conversation/prepare", "/f/conversation/prepare",
    "/backend-api/conversation/prepare", "/backend-api/f/conversation/prepare",
    # Guest/anonymous ChatGPT Send is POST /unauth-mweb/conversation/updates with form
    # field prompt= (Incognito / logged-out). Do NOT ignore that path — Prompt Logs / Block
    # would miss every guest Send. Poll-only updates (no prompt=) stay noise via is_noise().
    "/generate_autocompletions", "/conversation/implicit",
    "/connectors/", "/files/library",
    "/domainreliability/", "/service/update2",
    "/lat/r", "/backend-api/lat/r", "/backend-api/me", "/backend-api/accounts",
    "/backend-api/settings", "/backend-api/prompts",
    "/backend-api/shared_conversations", "/backend-api/gizmos",
    "/backend-api/system_hints", "/backend-api/conversation/init",
    # ChatGPT bootstrap / preference / feature-flag noise (often extracts as "set")
    "/backend-api/user_system_messages", "/backend-api/memories",
    "/backend-api/models", "/backend-api/subscriptions",
    "/backend-api/payments", "/backend-api/invoices",
    "/backend-api/user", "/f/conversation/init",
    # Cloudflare / bot challenges / fingerprint noise (NOT user prompts)
    "/cdn-cgi/", "/challenge-platform/", "/jsd/oneshot",
    "/api/v1/fm", "/cfm/", "/cf-challenge",
    # ChatGPT Realtime WebRTC voice handshake (SDP negotiation, NOT user attachments)
    "/realtime/session", "/realtime/sessions",
    # Datadog RUM / Telemetry endpoints
    "/rum", "/v2/rum", "/api/v2/rum", "/browser-intake", "/telemetry/datadog",
    # Perplexity / Claude noise endpoints & RPC streams
    "/search/v2/navigate", "/rest/rate_limits", "/api/event",
    "/api/telemetry", "/api/analytics", "/api/stats",
    "/streamtimeline", "/reportviewing", "/report_viewing", "/event_logging",
    "/read_state", "/clear_state", "/current_account", "/recent_conversations",
    "/starred_conversations",
    # Grok/xAI typeahead — /rest/suggestions/stream contains the /stream chat marker.
    "/suggestions",
    "/getconversation", "/listconversations", "/recordaction",
    # Activity pings & browser heartbeat
    "/activity", "/heartbeat", "/events",
    # Google WebChannel / Gemini session keepalive & transport pings (never user prompts)
    "/processSession", "/processsession", "/v1/processSession", "/v1/processsession",
    "/webchannel", "/channel/bind", "/channel/test",
    # Microsoft Copilot M365 App Actions / Midgard serverFn (GET/POST control plane).
    # Must pass through Guard MitM untouched — mutating → AppActionClientError HTTP 502.
    "/_serverfn", "/serverfn", "/hwav2", "/hwav2/",
    "/midgard/", "/appaction", "/app-action",
    # Antigravity / Gemini Code Assist bootstrap (not chat sends)
    "/v1internal:loadcodeassist", "/loadcodeassist",
    # Session / device / ads / cookie handshakes (Doubao, DeepAI, ByteDance, …)
    # Must never become Prompt Log rows or Pin false-blocks on page-open.
    "/ttwid", "ttwid", "/webid", "webid", "/tobid", "tobid",
    "/thrad-placement", "thrad-placement", "placement-proxy",
    "/mssdk", "device_register", "fingerprint", "/passport",
    "/sso/check", "risk_control", "antidirt", "/slardar", "/tea",
    "/client_ab", "/abtest", "remote_config", "feature_gate",
    "/cookie/check", "/set_cookie", "/get_cookie", "/boot/config",
    "/app_config", "/report/client", "/client_log", "/applog",
    "/web_id", "user_web_id", "/verify_device", "/check_device",
    "create_pow", "pow_challenge", "/presence", "/online_status",
    "/long_poll", "/longpoll", "/im/poll", "/notify/poll",
]

# Only these path markers are treated as real submitted chat prompts
CHAT_PATH_MARKERS = [
    "/conversation", "/completion", "/completions", "/chat/completions",
    "/messages", "/append_message", "/human_message", "/prompt",
    "/query", "/ask", "/generate", "/stream",
    "/backend-api/f/conversation", "/v1/messages", "/v1/chat",
    "/rest/prompts", "/api/chat", "/api/ask", "/api/query",
    "/api/openai/chat", "/perplexity_ask", "/rest/sse",
    "/api/copilot", "/chat", "/rest/thread", "/rest/entrypoint",
    "/computer/", "/rest/uploads",  # uploads still handled separately
    # Guest ChatGPT (Incognito / unauth) — form POST with prompt=
    "/unauth-mweb/conversation/updates", "/unauth-mweb/conversation",
    "/conversation/updates",
    # Copilot / Bing Sydney
    "/sydney/", "/chatoverstream", "/getresponse", "/chathub", "/c/api/",
    "/api/v0/chat", "/api/v0/", "/backend-anon", "/turing/conversation",
    # Broader AI chat APIs (DeepSeek / Poe / HF / custom / enterprise bots)
    "/api/v1/chat", "/api/v2/chat", "/api/v3/chat", "/api/v4/chat",
    "/v1/completions", "/v2/completions", "/chat/api", "/ai/chat",
    "/llm/", "/aichat", "/send_message", "/send-message", "/submit",
    "/generate_response", "/generate-response", "/user_message",
    "/rpc/chat", "/gateway/chat", "/assistant", "/bots/", "/bot/",
    "/inference", "/predict", "/respond", "/reply",
    "/generate_reply", "/generate-reply", "/chat/completions",
    "/v1/responses", "/responses", "/conversation/generate",
    # Grok / xAI / GraphQL / Modern AI chat endpoints
    "/app-chat", "/rest/app-chat", "/graphql", "/i/api/graphql",
    "/api/grok", "/grok/", "/v1/chat/completions", "/v2/chat/completions",
    "/api/generate", "/api/v1/generate", "/generate_content", "/run_model",
    # Gemini generate APIs (StreamGenerate is the real chat submit).
    # Do NOT list /batchexecute here — history/settings RPCs share that path and
    # must go through is_batchexecute_chat_submit() only.
    "/streamgenerate", "/streamgeneratecontent", "/generatecontent", "/_$stream",
    "/bardchatui",
    # Claude / Anthropic / DeepSeek / Perplexity / custom Target Websites
    "/chat_conversations", "/completion_messages",
    "/rest/chat", "/api/conversation", "/api/completions",
    "/api/v1/chat/completions", "/ask/stream", "/search/sse",
    "/anthropic.", "/performaction", "/perform_action",
    # DeepSeek web + API (chat.deepseek.com)
    "/api/v0/chat/completion", "/api/v0/chat/completions",
    "/chat/completion", "/powerchat", "/create_chat_completion",
    # Microsoft Copilot / Bing Chat / Edge Copilot extras
    "/edgesvc/chat", "/chat/reload", "/chathub/chat",
    "/sydney/chat", "/fetchresponse", "/chat/stream",
    # OpenAI Realtime Voice & WebSocket APIs
    "/v1/realtime", "/realtime",
    # Multimodal: Image Generation (OpenAI DALL-E, Midjourney, Stable Diffusion, Leonardo, Ideogram)
    "/v1/images/generations", "/images/generations", "/v1/images/edits", "/images/edits",
    "/api/generate_image", "/api/generate-image", "/api/images/generate", "/api/image",
    "/imagefx", "/imagen", "/draw", "/text2img", "/txt2img",
    # Multimodal: Video Generation (Sora, Runway, Kling, Pika, Luma, Haiper)
    "/v1/videos/generations", "/videos/generations", "/api/generate_video", "/api/generate-video",
    "/api/video", "/text2video", "/txt2video", "/sora", "/runway",
    # Multimodal: Audio / Music / Voice (Suno, Udio, ElevenLabs, Gemini Voice)
    "/v1/audio/speech", "/audio/speech", "/v1/audio/transcriptions", "/audio/transcriptions",
    "/api/generate_music", "/api/generate_audio", "/musicfx", "/api/tts", "/text2speech", "/txt2speech", "/synthesize",
]

GEMINI_CHAT_RPCS = {
    "hR32Ce", "vyAQhe", "wXbdQc", "StreamGenerate", "GenerateContent",
    "qXbBfe", "otAQvf", "f6B7Re", "u0s7Td", "mK44yd", "wQ49ae", "cMcP0b",
    "ImageFX", "MusicFX", "VideoFX", "GenerateImages", "StreamGenerateImages",
}

# Hyphenated / explicit locale tags ONLY.
# Never list bare 2-letter codes (it/he/id/uk/…) — those are real typed words.
BATCHEXECUTE_LOCALE_JUNK = {
    "en",
    "en-in", "en-us", "en-gb", "en-au", "en-ca", "en-nz",
    "ta-in", "hi-in", "es-es", "es-mx", "fr-fr", "de-de",
    "pt-br", "pt-pt", "zh-cn", "zh-tw", "zh-hk", "ja-jp", "ko-kr",
    "ar-sa", "ar-ae", "ru-ru", "it-it", "nl-nl", "sv-se", "pl-pl",
    "flash",  # Gemini model crumb, not a typed prompt
}

# Subdomains that are never chat UIs (analytics / CDN / challenges)
NOISE_HOST_PREFIXES = (
    "count.", "cdn.", "static.", "assets.", "telemetry.", "analytics.",
    "metrics.", "events.", "pixel.", "beacon.", "suggest.",
)

# Static asset noise (file extensions)
NOISE_EXTENSIONS = re.compile(
    r"\.(js|css|png|jpg|jpeg|gif|svg|ico|woff|woff2|ttf|eot|map|webp)$",
    re.IGNORECASE
)

# HTTP/RPC envelope keys — recurse INTO these objects/arrays, but NEVER treat a
# bare string under these names as the user prompt (that caused "request predict").
_WIRE_CONTAINER_KEYS = frozenset({
    "body", "request_body", "payload", "data", "arguments", "args",
    "params", "parameters", "variables", "operation", "request", "options",
    "tool_arguments", "function_call", "tool_calls", "query_variables",
    "input_data", "chat_request", "send_request", "widget_state", "widget_states",
})

# Universal prompt field names — any admin-added domain, any JSON shape.
# Covers: OpenAI/ChatGPT, Claude/Anthropic, Gemini, Grok, Perplexity, DeepSeek,
# Copilot, Poe, HuggingFace, LMStudio, Ollama, LiteLLM, custom enterprise AI,
# URL-encoded forms, XML/SOAP, plain-text, voice transcripts, and future AIs.
# Wire containers (body/data/payload/args/…) are intentionally excluded — nest only.
_UNIVERSAL_PROMPT_KEYS = (
    # Standard chat/completion keys
    "query", "query_str", "prompt", "input", "input_text", "inputs", "text",
    "message", "question", "user_input", "last_query", "user_query",
    "rawUserQuery", "utterance", "userMessage", "content", "instruction",
    "search_query", "q", "follow_up_input", "user_message", "dsl_query",
    "search_focus", "user_text", "chat_input", "message_text",
    "followup", "follow_up", "search", "ask", "query_text",
    "prompt_text", "user_prompt", "userPrompt", "chat_message", "msg",
    # Extended: Grok / X.AI / DeepSeek / Mistral / Cohere / AI21 / Qwen
    "human_input", "user_turn", "turn_input", "message_input", "messageInput",
    "chat_query", "user_content", "request_text", "prompt_input",
    "user_message_text", "human_message", "ask_text", "user_ask",
    "chat_text", "input_message", "send_text", "user_send",
    "conversation_input", "dialogue_input", "human_turn", "user_input_text",
    # Coding AI & Agent Prompts (Cursor / Windsurf / Devin / OpenCode / Aider)
    "code_query", "code_prompt", "instruction_text", "user_instruction",
    "task", "task_description", "code", "code_input", "edit_instruction",
    # RAG, Vector Search & Enterprise Search
    "search_term", "query_input", "retrieval_query", "context_query",
    # Agent Frameworks (LangChain, CrewAI, AutoGen, Flowise, Dify)
    "user_request", "agent_input", "user_action", "user_message_content",
    "formatted_prompt", "prompt_template", "parts", "user_parts", "prompt_parts",
    "talk", "speak", "say",
    # Enterprise / custom AI APIs (chat_body only — not generic body/data/payload)
    "chat_body",
    "user_query_text", "natural_language", "nl_query", "user_nl",
    "human_text", "customer_input", "end_user_input", "end_user_message",
    # LLM inference servers (Ollama, LMStudio, LiteLLM, vLLM, TGI, LocalAI)
    "prompt_str", "prompt_text_input", "raw_prompt", "user_prompt_text",
    "input_prompt", "completion_prompt", "generate_prompt",
    # Voice / Realtime Audio / Multimodal Transcription
    "transcript", "transcription", "contents", "speech", "voice_text",
    "audio_transcript", "speech_input", "voice_input",
    "audio_text", "spoken_text", "stt_text", "spoken_query", "transcribed_text",
    "dictated_text", "voice_prompt", "speech_prompt",
    # Character.ai turn candidates / Meta AI GraphQL message
    "raw_content", "sensitive_string_value",
    # Streamlit widget states & modern UI fields
    "string_value", "stringValue",
    # Prompt Engineering, DSPy, Flowise, Dify & Workflow Frameworks
    "action_input", "thought_input", "template_inputs", "agent_task",
    "goal", "user_goal", "user_query_string", "chat_prompt", "direct_prompt",
    "user_text_input", "completion_input", "generate_input", "instances",
    # Multimodal: Image Generation (Gemini Imagen, DALL-E, Midjourney, Leonardo, Ideogram)
    "image_prompt", "image_description", "positive_prompt", "negative_prompt",
    "text_prompt", "text_prompts", "art_style", "aspect_ratio_prompt", "caption",
    "image_query", "visual_prompt", "style_prompt", "img_prompt", "generation_prompt",
    # Multimodal: Video Generation (Sora, Runway, Kling, Pika, Luma)
    "video_prompt", "motion_prompt", "camera_prompt", "script", "scene_description", "video_text",
    # Multimodal: Audio / Music / Voice (Suno, Udio, ElevenLabs, Gemini Voice)
    "lyrics", "song_description", "style_tags", "music_prompt", "sound_prompt",
    "voice_style", "tts_text", "audio_prompt", "audio_query",
)

# Deduplicate identical events per domain within this window (seconds).
# Collapses near-simultaneous browser double-submits (~50–200ms apart) only.
DEDUPE_TTL = 1.0
# 3 seconds debounce for duplicate packet retransmissions only (never suppresses repeat user tests)
BLOCK_DEDUPE_TTL = 3.0
# Same prompt text again AFTER this gap = NEW user send → fresh evaluate + Prompt Log.
# Within 1s = same burst / retry → reuse decision (no duplicate skip of a real re-send).
REPEAT_SEND_GAP = 1.0
# Typing bursts: observe each keystroke, commit once.
# Same rule for ALL admin Target Websites — not per-domain hardcode.
# Keep holds SHORT — long sleeps on the mitm request thread caused intermittent
# misses across every Target domain (browser abort / race / supersede).
COMPOSER_DRAFT_TTL = 0.22
COMPOSER_DRAFT_MAX_GROW = 8
COMPOSER_STABILITY_HOLD = 0.12
COMPOSER_STABILITY_HOLD_SHORT = 0.18  # len <= 12
COMPOSER_STABILITY_HOLD_TINY = 0.22   # len <= 3
COMPOSER_HOLD_MAX_LEN = 120
COMPOSER_PREFIX_WINDOW = 0.7

# ─────────────────────────────────────────────
# In-memory Caches
# ─────────────────────────────────────────────

_cached_domains: dict = DEFAULT_TARGET_DOMAINS.copy()
_cached_blocked: dict = {}  # domain -> platform_name (full site lock)
_cached_roles: dict[str, str] = {}  # domain -> host_role (ui|chat|file|"")
_cached_apps_monitor: set[str] = set()  # domains with Apps Monitor ON (desktop gate)
_cached_apps_platform: dict = {}  # apps-monitor host -> platform name (desktop predict labels)
# Target Apps "Block": locks ONLY desktop-app traffic for these domains (never the website).
_cached_blocked_apps: dict = {}  # domain -> platform_name
# Gemini Ask (Ask Gemini side panel in Chrome): own Monitor / Block, separate from
# the website (monitored / block_site) and the desktop app (apps_monitor / block_app).
_cached_ask_monitor: set[str] = set()
_cached_blocked_ask: dict = {}  # domain -> platform_name
_cached_web_monitored: set[str] = set()  # website Monitor ON (browser tab predict gate)
_ASK_CHAT_HOSTS = (
    "geminiweb-pa.clients6.google.com",
    "generativelanguage.googleapis.com",
    "alkalimakersuite-pa.clients6.google.com",
    "content-alkalicore-pa.googleapis.com",
    "aitk.googleapis.com",
)
# Target groups share file-upload cache.
_cached_families: dict[str, frozenset[str]] = {}
_cached_rules: list = []   # regex rules: {"name", "pattern", "regex", "action", "warning_message"}
_cached_rule_catalog: dict[str, dict] = {}  # all active rules by name — from admin UI only
_cached_has_ai_bot = False
_rules_fetch_ok = False  # True after at least one successful /rules fetch
_domains_fetched_at: float = 0
_rules_fetched_at: float = 0
_controls_fetched_at: float = 0
_controls_from_backend = False
_cache_lock = threading.RLock()
_bg_config_refresh_started = False
_recent_prompts: dict = {}  # key -> timestamp
# domain|prompt -> (ts, decision_tuple) so ChatGPT double-fire cannot bypass a BLOCK
_recent_decisions: dict = {}
_eval_inflight: dict = {}  # key -> threading.Event — coalesce parallel evaluates
# Hooks run on a thread pool: guards _recent_prompts / _recent_decisions / _eval_inflight.
_dedupe_lock = threading.RLock()
_composer_draft: dict = {}  # domain -> (prompt, timestamp) — latest observed composer text
_composer_lock = threading.Lock()
_cached_controls: dict = {
    "enabled": False,
    "block_upload": False,
    "upload_warning": "",
    "upload_target_websites": "",
    "enable_ollama_inspection": False,
    "ollama_inspection_target_websites": "",
    "ollama_block_message": "",
    "enable_prompt_optimization": False,
    "block_download": False,
    "download_target_websites": "",
    "download_block_message": "",
    "block_file_extension": False,
    "file_extension_mode": "block_listed",
    "restricted_file_extensions": "",
    "allowed_file_extensions": "",
    "file_extension_target_websites": "",
    "file_extension_block_message": "",
    "governance_target_websites": "",
    "governance_block_message": "",
    # Guard-only MitM inject (extension Off) — clipboard / drag-drop / screenshot
    "block_clipboard": False,
    "clipboard_target_websites": "",
    "clipboard_block_message": "",
    "block_drag_drop": False,
    "drag_drop_target_websites": "",
    "drag_drop_block_message": "",
    "block_screenshot": False,
    "screenshot_target_websites": "",
    "screenshot_block_message": "",
    # Corporate account: only logins of these email domains may Send
    "enforce_corporate_domains": False,
    "corporate_email_domains": "",
    "corporate_target_websites": "",
    "corporate_block_message": "",
}


def _controls_dict_from_payload(c: dict, *, default_enabled: bool = False) -> dict:
    """Normalize /api/browser-ai/controls (or governance disk cache) into MitM cache shape."""
    return {
        "enabled": bool(c.get("enabled", default_enabled)),
        "block_upload": bool(c.get("block_upload", False)),
        "upload_warning": (c.get("upload_warning") or "").strip(),
        "upload_target_websites": (c.get("upload_target_websites") or "").strip(),
        "enable_ollama_inspection": bool(c.get("enable_ollama_inspection", False)),
        "ollama_inspection_target_websites": (c.get("ollama_inspection_target_websites") or "").strip(),
        "ollama_block_message": (c.get("ollama_block_message") or "").strip(),
        # Own Browser Settings switch — must not require Ollama Inspection ON.
        "enable_prompt_optimization": bool(c.get("enable_prompt_optimization", False)),
        "block_download": bool(c.get("block_download", False)),
        "download_target_websites": (c.get("download_target_websites") or "").strip(),
        "download_block_message": (c.get("download_block_message") or "").strip(),
        "block_file_extension": bool(c.get("block_file_extension", False)),
        "file_extension_mode": (c.get("file_extension_mode") or "block_listed").strip() or "block_listed",
        "restricted_file_extensions": (c.get("restricted_file_extensions") or "").strip(),
        "allowed_file_extensions": (c.get("allowed_file_extensions") or "").strip(),
        "file_extension_target_websites": (c.get("file_extension_target_websites") or "").strip(),
        "file_extension_block_message": (c.get("file_extension_block_message") or "").strip(),
        "governance_target_websites": (c.get("governance_target_websites") or "").strip(),
        "governance_block_message": (c.get("governance_block_message") or "").strip(),
        "block_clipboard": bool(c.get("block_clipboard", False)),
        "clipboard_target_websites": (c.get("clipboard_target_websites") or "").strip(),
        "clipboard_block_message": (c.get("clipboard_block_message") or "").strip(),
        "block_drag_drop": bool(c.get("block_drag_drop", False)),
        "drag_drop_target_websites": (c.get("drag_drop_target_websites") or "").strip(),
        "drag_drop_block_message": (c.get("drag_drop_block_message") or "").strip(),
        "block_screenshot": bool(c.get("block_screenshot", False)),
        "screenshot_target_websites": (c.get("screenshot_target_websites") or "").strip(),
        "screenshot_block_message": (c.get("screenshot_block_message") or "").strip(),
        "enforce_corporate_domains": bool(c.get("enforce_corporate_domains", False)),
        "corporate_email_domains": (c.get("corporate_email_domains") or "").strip(),
        "corporate_target_websites": (c.get("corporate_target_websites") or "").strip(),
        "corporate_block_message": (c.get("corporate_block_message") or "").strip(),
    }

_UPLOAD_FILE_CACHE: dict[str, dict] = {}
_UPLOAD_FILE_QUEUES: dict[str, list[dict]] = {}
_UPLOAD_FILE_CACHE_LOCK = threading.Lock()
_UPLOAD_FILE_CACHE_TTL = 60 * 60  # an attached file waits this long for its Send


def _env_int(name: str, default: int, *, lo: int = 1, hi: int = 1 << 31) -> int:
    try:
        v = int(str(os.getenv(name, str(default)) or default).strip())
    except Exception:
        v = default
    return max(lo, min(hi, v))


# One Send may attach any number of files — no count cap that drops mid-batch.
# Override with GATEWAY_UPLOAD_FILE_QUEUE_MAX / GATEWAY_UPLOAD_FILE_CACHE_MAX if needed.
_UPLOAD_FILE_CACHE_MAX = _env_int("GATEWAY_UPLOAD_FILE_CACHE_MAX", 1 << 31, lo=100, hi=1 << 31)
_UPLOAD_FILE_QUEUE_MAX = _env_int("GATEWAY_UPLOAD_FILE_QUEUE_MAX", 1 << 31, lo=100, hi=1 << 31)
# Only treat "latest upload" as this Send's file if the upload was this recent.
# Prevents typed prompts from becoming "[FILE UPLOAD] attachment" after an old pick.
# No short Send window: any upload still waiting for its Send (not yet consumed, still in
# cache) belongs to the next Send, however long the user took. Was 45s / 15s.
_UPLOAD_LATEST_MATCH_TTL = max(float(_UPLOAD_FILE_CACHE_TTL), 900.0)
_MULTI_FILE_VISION_MAX = _env_int("GATEWAY_MULTI_FILE_VISION_MAX", 1 << 31, lo=1, hi=1 << 31)


def bulk_extract_workers(n_jobs: int, *, floor: int = 4, ceiling: int = 64) -> int:
    """Scale extract/scan threads for large multi-file Sends (1000+ files) without oversubscribing."""
    try:
        n_jobs = int(n_jobs or 0)
    except Exception:
        n_jobs = 0
    if n_jobs <= 1:
        return 1
    try:
        cpu = int(os.cpu_count() or 4)
    except Exception:
        cpu = 4
    # Prefer more workers on big batches; cap so OCR/PDF locks do not thrash.
    try:
        ceiling = _env_int("GATEWAY_BULK_EXTRACT_WORKERS", ceiling, lo=floor, hi=128)
    except Exception:
        pass
    target = max(floor, min(ceiling, max(cpu * 2, 8), n_jobs))
    return max(1, min(n_jobs, target))

# Sticky map for Referer-less CDN uploads.
# Values are rings of recent {domain, ts, port, conn_id} — NOT a single last-wins slot.
# On laptops every peer is 127.0.0.1; last-wins alone cross-bound ChatGPT↔Claude CDN PUTs.
_CLIENT_TARGET_STICKY: dict[str, list] = {}
_CLIENT_TARGET_STICKY_LOCK = threading.Lock()
_CLIENT_TARGET_STICKY_TTL = 10 * 60
# When 2+ distinct Target domains were sticky-active this recently, refuse IP-level guess.
_CLIENT_TARGET_STICKY_AMBIGUOUS_S = 90.0
_CLIENT_TARGET_STICKY_RING = 12
# Shared disk lock for recent_extension_evals.json (proxy + extension same process).
_RECENT_EVALS_DISK_LOCK = threading.RLock()


def _fetch_json(url: str, timeout: float | None = None) -> dict | None:
    """Fetch JSON from the configured backend without redirecting credentials locally."""
    if not url or not (url.startswith("http://") or url.startswith("https://")):
        return None
    candidate_urls = [url]
    for target_url in candidate_urls:
        try:
            req = urllib.request.Request(target_url, headers=_backend_headers(), method="GET")
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=timeout or _BACKEND_FETCH_TIMEOUT) as resp:
                if resp.status == 200:
                    raw = resp.read().decode("utf-8")
                    if raw.lstrip().lower().startswith("<!doctype") or raw.lstrip().lower().startswith("<html"):
                        continue
                    return json.loads(raw)
        except Exception:
            continue
    return None


def _normalize_domain(raw: str) -> str:
    """Normalize admin Target domain values like 'https://example.com/' -> 'example.com'."""
    domain = (raw or "").strip().lower()
    if not domain:
        return ""
    # Strip scheme
    if "://" in domain:
        domain = domain.split("://", 1)[1]
    # Strip path/query/fragment and port
    domain = domain.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if domain.startswith("[") and "]" in domain:
        domain = domain[1:domain.index("]")]
    elif domain.count(":") == 1 and domain.rsplit(":", 1)[1].isdigit():
        domain = domain.rsplit(":", 1)[0]
    # Strip wildcards (*.example.com -> example.com) and leading/trailing dots
    domain = domain.lstrip("*.").strip(".")
    # Strip leading www.
    if domain.startswith("www."):
        domain = domain[4:]
    return domain


def _build_target_families(targets: list) -> dict[str, frozenset[str]]:
    """Group admin-added Target Websites for upload-cache sharing.

    Same platform_name, parent_id tree, or subdomain overlap → one family.
    No hardcoded product domain lists.
    """
    active: list[dict] = []
    for t in targets or []:
        d = _normalize_domain(t.get("domain", ""))
        if not d:
            continue
        apps_on = bool(t.get("apps_monitor_enabled")) if "apps_monitor_enabled" in t else False
        if not (t.get("monitored") or t.get("block_site") or apps_on):
            continue
        active.append({**t, "_domain": d})

    domains = [t["_domain"] for t in active]
    if not domains:
        return {}

    parent: dict[str, str] = {d: d for d in domains}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    id_to_domain = {t["id"]: t["_domain"] for t in active if t.get("id")}

    by_platform: dict[str, list[str]] = {}
    for t in active:
        d = t["_domain"]
        pname = (t.get("platform_name") or d).strip().lower()
        by_platform.setdefault(pname, []).append(d)
    for group in by_platform.values():
        for i in range(1, len(group)):
            union(group[0], group[i])

    for t in active:
        d = t["_domain"]
        pid = (t.get("parent_id") or "").strip()
        if pid and pid in id_to_domain:
            union(d, id_to_domain[pid])

    for d in domains:
        for other in domains:
            if d != other and (d.endswith("." + other) or other.endswith("." + d)):
                union(d, other)

    groups: dict[str, set[str]] = {}
    for d in domains:
        groups.setdefault(find(d), set()).add(d)

    return {d: frozenset(groups[find(d)]) for d in domains}


def _apply_targets_from_data(data: dict) -> None:
    """Update in-memory target maps from a successful backend payload."""
    global _cached_domains, _cached_blocked, _cached_roles, _cached_apps_monitor, _cached_families, _domains_fetched_at
    global _cached_apps_platform
    global _cached_blocked_apps, _cached_ask_monitor, _cached_blocked_ask, _cached_web_monitored
    targets = data.get("targets", []) if isinstance(data, dict) else []
    # Auto-learned API/upload hosts of Monitored Targets → monitor-only rows with the
    # Target's platform (same upload family), so their prompts/uploads are checked too.
    # ChatGPT/Claude desktop CDN/API siblings are filtered in companion_hosts (browser
    # hardcode = Gemini + Copilot only).
    try:
        from companion_hosts import merge_into_targets, is_desktop_only_companion

        targets = merge_into_targets(targets)
    except Exception as e:
        print(f"[Gateway Proxy WARNING] companion hosts merge failed: {e}")
        is_desktop_only_companion = lambda _h: False  # type: ignore
    new_blocked_apps: dict = {}
    new_ask: set[str] = set()
    new_blocked_ask: dict = {}
    new_web_mon: set[str] = set()
    new_map = {}
    new_blocked = {}
    new_roles = {}
    new_apps: set[str] = set()
    new_apps_plat: dict[str, str] = {}
    for t in targets:
        domain = _normalize_domain(t.get("domain", ""))
        # Never treat DLP/rule action strings ("block"/"monitor") as Target toggles —
        # that falsely SITE-BLOCKed chatgpt.com when action meant a Guard rule.
        monitored = bool(t.get("monitored")) or str(t.get("status") or "").upper() in (
            "MONITORED",
            "ACTIVE",
        )
        if "block_site" in t:
            block_site = bool(t.get("block_site"))
        else:
            # Legacy disk cache: status BLOCKED = full-site lock only.
            block_site = str(t.get("status") or "").upper() == "BLOCKED"
        # Apps Monitor ON → desktop only (never put host on browser monitor map).
        # Browser Monitor OFF + Apps ON used to still MitM-predict gemini.google.com tabs.
        apps_on = bool(t.get("apps_monitor_enabled")) if "apps_monitor_enabled" in t else False
        platform = t.get("platform_name") or domain or "AI Platform"
        role = (t.get("host_role") or "").strip().lower()
        if role not in ("ui", "chat", "file"):
            role = ""
        # Auto-learned companion_of rows must never promote ChatGPT/Claude desktop CDNs
        # into the browser website map (admin-explicit Target rows still allowed).
        if t.get("companion_of") and domain and is_desktop_only_companion(domain):
            continue
        # Browser DLP / Prompt Logs / site policy: Target "Monitored" or full-site Block only.
        if domain and (monitored or block_site):
            new_map[domain] = platform
            new_roles[domain] = role
        if domain and block_site:
            new_blocked[domain] = platform
        if domain and apps_on:
            new_apps.add(domain)
            new_apps_plat[domain] = platform
        if domain and bool(t.get("block_app")):
            new_blocked_apps[domain] = platform
        if domain and monitored:
            new_web_mon.add(domain)
        ask_on = bool(t.get("ask_monitor_enabled"))
        block_ask = bool(t.get("block_ask"))
        if domain and (ask_on or block_ask):
            # Must reach Guard so the Ask panel can be checked / locked on its own.
            new_map.setdefault(domain, platform)
            new_roles.setdefault(domain, role)
            for h in _ASK_CHAT_HOSTS:
                new_map.setdefault(h, platform)
                new_roles.setdefault(h, "chat")
            if ask_on:
                new_ask.add(domain)
                new_ask.update(_ASK_CHAT_HOSTS)
            if block_ask:
                new_blocked_ask[domain] = platform
                for h in _ASK_CHAT_HOSTS:
                    new_blocked_ask.setdefault(h, platform)
    # Companion API hosts stay on Guard MitM for Copilot/Gemini Ask (no DIRECT).
    # Monitor map only — never inherit full-site Block (would lock login.microsoftonline etc.).
    _COPILOT_COMPANIONS = (
        "sydney.bing.com", "edgeservices.bing.com", "substrate.office.com",
        "copilot.cloud.microsoft", "cloud.microsoft", "svc.cloud.microsoft",
        "cr.m365copilotapp.svc.cloud.microsoft", "m365copilotapp.svc.cloud.microsoft",
        "res.public.onecdn.static.microsoft", "onecdn.static.microsoft",
        "login.microsoftonline.com",
        # graph.microsoft.com stays out — MitM breaks Teams/Office (PAC also keeps it DIRECT).
        # Copilot file attach → OneDrive PUT bytes (parent walk also matches tenant hosts).
        "my.microsoftpersonalcontent.com",
        "microsoftpersonalcontent.com",
        "sharepoint.com",
    )
    _GEMINI_COMPANIONS = (
        "generativelanguage.googleapis.com", "www.googleapis.com",  # no bare googleapis.com (all Google APIs)
        "clients6.google.com", "alkalimakersuite-pa.clients6.google.com",
        "content-alkalicore-pa.googleapis.com", "aitk.googleapis.com",
        # Browser Gemini File API upload host (Referer=gemini.google.com).
        "content-push.googleapis.com",
        # Ask Gemini Chrome side-panel chat host.
        "geminiweb-pa.clients6.google.com",
    )
    def _target_hit(needles: tuple[str, ...], *, apps_only: bool = False) -> str:
        """Match Target host. apps_only=True → Apps Monitor ON (even when Browser Monitor OFF)."""
        if apps_only:
            # Browser map may omit apps-only Targets — still match new_apps for API companions.
            for a in new_apps:
                al = (a or "").lower()
                for n in needles:
                    if al == n or al.endswith("." + n) or n.endswith("." + al):
                        return al
            return ""
        for d, plat in new_map.items():
            dl = (d or "").lower()
            for n in needles:
                if dl == n or dl.endswith("." + n):
                    return plat or d
        return ""
    # Copilot companions only when Copilot Target has Apps Monitor OR Browser Monitor
    # (browser Copilot tabs need sydney/substrate; desktop gated separately in evaluate).
    copilot_plat = _target_hit(("copilot.microsoft.com", "copilot.cloud.microsoft", "copilot.com", "bing.com"))
    if copilot_plat:
        for h in _COPILOT_COMPANIONS:
            new_map.setdefault(h, copilot_plat)
            new_roles.setdefault(h, "ui")
    # Desktop Copilot chats go to sydney/substrate — inherit Apps Monitor from Copilot Target
    # so classify=app traffic is not silently Allowed (no Redact / no toast).
    # Chat backends only — never login/CDN/graph (would over-tag MS auth as Apps Monitor).
    _COPILOT_CHAT_APPS = (
        "sydney.bing.com", "edgeservices.bing.com", "substrate.office.com",
        "copilot.cloud.microsoft",
        "cr.m365copilotapp.svc.cloud.microsoft", "m365copilotapp.svc.cloud.microsoft",
    )
    _cop_app = _target_hit(
        ("copilot.microsoft.com", "copilot.cloud.microsoft", "copilot.com", "bing.com"),
        apps_only=True,
    )
    if _cop_app:
        for h in _COPILOT_CHAT_APPS:
            new_apps.add(h)
            new_apps_plat.setdefault(h, new_apps_plat.get(_cop_app, _cop_app))
        _cop_plat = new_apps_plat.get(_cop_app, _cop_app)
        for h in (
            "my.microsoftpersonalcontent.com",
            "microsoftpersonalcontent.com",
            "sharepoint.com",
        ):
            # Apps Monitor set + platform map — OneDrive PUT bytes must inherit Apps ON
            # so upload-time predict/log runs when Browser Monitor is OFF.
            new_apps.add(h)
            new_apps_plat.setdefault(h, _cop_plat)
    # Gemini Ask chat APIs + oauth2 — do not pull Antigravity cloudcode hosts here.
    gemini_plat = _target_hit(("gemini.google.com", "bard.google.com"))
    if gemini_plat:
        for h in _GEMINI_COMPANIONS:
            new_map.setdefault(h, gemini_plat)
            new_roles.setdefault(h, "ui")
        # oauth2 needed for Gemini Ask EXE 443 path.
        new_map.setdefault("oauth2.googleapis.com", gemini_plat)
        new_roles.setdefault("oauth2.googleapis.com", "ui")
    # Gemini Ask chat APIs only (not every googleapis CDN sibling).
    _GEMINI_CHAT_APPS = (
        "generativelanguage.googleapis.com",
        "alkalimakersuite-pa.clients6.google.com",
        "content-alkalicore-pa.googleapis.com",
        "aitk.googleapis.com",
        "oauth2.googleapis.com",
        "content-push.googleapis.com",
        "geminiweb-pa.clients6.google.com",
    )
    _gem_app = _target_hit(("gemini.google.com", "bard.google.com"), apps_only=True)
    if _gem_app:
        for h in _GEMINI_CHAT_APPS:
            new_apps.add(h)
            new_apps_plat.setdefault(h, new_apps_plat.get(_gem_app, _gem_app))
    # Full App/Site Block: chat API companions inherit Block so egress cannot
    # soft-DIRECT past the UI host. Never inherit onto login/CDN/oauth hosts.
    def _blocked_hit(needles: tuple[str, ...]) -> str:
        for d, plat in new_blocked.items():
            dl = (d or "").lower()
            for n in needles:
                if dl == n or dl.endswith("." + n) or n.endswith("." + dl):
                    return plat or d
        return ""

    # Target Websites: no ChatGPT/Claude companion hardcode. Site Block applies to the
    # admin domain (+ subdomains) only; extra hosts require explicit Target rows.
    # Desktop Apps Block: inherit chat API locks so EXE egress cannot soft-DIRECT.
    _CHATGPT_APP_CHAT = (
        "api.openai.com",
        "oaiusercontent.com",
        "files.oaiusercontent.com",
    )
    for d, plat in new_blocked_apps.items():
        dl = (d or "").lower()
        if any(
            dl == n or dl.endswith("." + n) or n.endswith("." + dl)
            for n in ("chatgpt.com", "chat.openai.com", "openai.com")
        ):
            # Apps-only: these API siblings must NEVER enter the browser (website) map.
            for h in _CHATGPT_APP_CHAT:
                new_blocked_apps.setdefault(h, plat or d)
            break
    for d, plat in list(new_blocked_apps.items()):
        dl = (d or "").lower()
        if dl == "claude.ai" or dl.endswith(".claude.ai") or "claude.ai".endswith("." + dl):
            new_blocked_apps.setdefault("api.anthropic.com", plat or d)
            break

    # Apps Monitor ON: ChatGPT / Claude desktop API siblings inherit apps tagging
    # (website Browser Monitor alone does not auto-add these hosts).
    _CHATGPT_APP_APIS = (
        "api.openai.com",
        "oaiusercontent.com",
        "files.oaiusercontent.com",
    )
    _gpt_app = _target_hit(("chatgpt.com", "chat.openai.com", "openai.com"), apps_only=True)
    if _gpt_app:
        for h in _CHATGPT_APP_APIS:
            new_apps.add(h)
            new_apps_plat.setdefault(h, new_apps_plat.get(_gpt_app, _gpt_app))
    _cla_app = _target_hit(("claude.ai",), apps_only=True)
    if _cla_app:
        new_apps.add("api.anthropic.com")
        new_apps_plat.setdefault("api.anthropic.com", new_apps_plat.get(_cla_app, _cla_app))

    if _blocked_hit(("copilot.microsoft.com", "copilot.cloud.microsoft", "copilot.com", "bing.com")):
        for h in _COPILOT_CHAT_APPS:
            new_map.setdefault(h, copilot_plat or "Copilot")
            new_roles.setdefault(h, "chat")
            new_blocked.setdefault(h, copilot_plat or "Copilot")

    # Chat APIs only — never oauth2/accounts (would break Google sign-in globally).
    _GEMINI_CHAT_BLOCK = (
        "generativelanguage.googleapis.com",
        "alkalimakersuite-pa.clients6.google.com",
        "content-alkalicore-pa.googleapis.com",
        "aitk.googleapis.com",
    )
    if _blocked_hit(("gemini.google.com", "bard.google.com")):
        for h in _GEMINI_CHAT_BLOCK:
            new_map.setdefault(h, gemini_plat or "Gemini")
            new_roles.setdefault(h, "chat")
            new_blocked.setdefault(h, gemini_plat or "Gemini")

    with _cache_lock:
        _cached_domains = new_map
        _cached_blocked = new_blocked
        _cached_roles = new_roles
        _cached_apps_monitor = set(new_apps)
        _cached_apps_platform = dict(new_apps_plat)
        _cached_blocked_apps = new_blocked_apps
        _cached_ask_monitor = set(new_ask)
        _cached_blocked_ask = new_blocked_ask
        _cached_web_monitored = set(new_web_mon)
        _cached_families = _build_target_families(targets)
        _domains_fetched_at = time.time()
    print(
        f"[Gateway Proxy] Refreshed {len(new_map)} target domains "
        f"({len(new_blocked)} full-site locks, {len(new_blocked_apps)} app locks, {len(new_blocked_ask)} ask locks, {len(new_apps)} apps-monitor, "
        f"{len(_cached_families)} upload families) from backend."
    )


def is_apps_monitor_enabled(host: str) -> bool:
    """True when Target → Apps Monitor is ON for this host (desktop DLP gate).

    Companion chat backends (substrate/sydney for Copilot, googleapis for Gemini Ask)
    inherit ON from their Target family — desktop Sends rarely hit the UI hostname.
    """
    get_target_domains()
    h = _normalize_domain(host)
    if not h:
        return False
    aliases = {h}
    if h.startswith("www."):
        aliases.add(h[4:])
    else:
        aliases.add("www." + h)
    # Family companions (Copilot substrate, Gemini APIs, …) share Apps Monitor with Target.
    try:
        from guard_platform import _desktop_sticky_aliases

        aliases |= set(_desktop_sticky_aliases(h) or ())
    except Exception:
        pass
    with _cache_lock:
        apps = set(_cached_apps_monitor)
    for a in apps:
        an = _normalize_domain(a)
        if not an:
            continue
        if an in aliases or any(c == an or c.endswith("." + an) or an.endswith("." + c) for c in aliases):
            return True
        # Sticky family of an Apps-ON Target covers this companion host.
        try:
            from guard_platform import _desktop_sticky_aliases

            if aliases & set(_desktop_sticky_aliases(an) or ()):
                return True
        except Exception:
            pass
    return False


def get_apps_target(host: str) -> tuple[str, str]:
    """(domain, platform) of the Target App (Apps Monitor ON) that owns this host, else ("", "").

    Desktop-app traffic is predicted against Apps Monitor Targets only; the browser (website)
    map is never consulted here, so Browser Monitor and Apps Monitor stay independent.
    """
    if not is_apps_monitor_enabled(host):
        return "", ""
    h = _normalize_domain(host)
    with _cache_lock:
        apps = set(_cached_apps_monitor)
        plats = dict(_cached_apps_platform)
    best = ""
    for a in apps:
        an = _normalize_domain(a)
        if an and (h == an or h.endswith("." + an)) and len(an) > len(best):
            best = an
    dom = best or h
    plat = plats.get(best) or plats.get(dom) or ""
    if not plat:
        for a, p in plats.items():
            an = _normalize_domain(a)
            if an and (dom == an or dom.endswith("." + an)):
                plat = p
                break
    return dom, plat or dom


def _refresh_targets_from_backend() -> None:
    global _targets_refresh_inflight
    # Single-flight: agent + MitM + first-pull must not pile concurrent /targets GETs.
    with _targets_refresh_lock:
        if _targets_refresh_inflight:
            return
        _targets_refresh_inflight = True
    try:
        _refresh_targets_from_backend_unlocked()
    finally:
        with _targets_refresh_lock:
            _targets_refresh_inflight = False


def _refresh_targets_from_backend_unlocked() -> None:
    data = None
    if GATEWAY_BACKEND_URL:
        data = _fetch_json(f"{GATEWAY_BACKEND_URL}/api/browser-ai/targets?{_agent_governance_qs()}")
        if data is None:
            data = _fetch_json(f"{GATEWAY_BACKEND_URL}/api/browser-ai/targets")
    if data is not None:
        _apply_targets_from_data(data)
    elif not _cached_domains or not _cached_apps_monitor:
        # Offline fallback — also when browser map exists but Apps Monitor set is empty.
        from guard_platform import data_dir
        for cf in ("targets_cache.json", "chrome_storage_cache.json"):
            fp = os.path.join(data_dir(), cf)
            if os.path.isfile(fp):
                try:
                    with open(fp, "r", encoding="utf-8") as f:
                        c_data = json.load(f)
                    if cf == "targets_cache.json" and isinstance(c_data, dict):
                        b_set = set(c_data.get("blocked_hosts", []) or [])
                        a_set = set(c_data.get("apps_monitor_hosts", []) or [])
                        ba_set = set(c_data.get("blocked_app_hosts", []) or [])
                        a_set |= ba_set
                        host_list = list(c_data.get("hosts", []) or [])
                        seen_h: set[str] = set()
                        targets_fb: list[dict] = []
                        for h in host_list:
                            if not h or h in seen_h:
                                continue
                            seen_h.add(h)
                            targets_fb.append({
                                "domain": h,
                                "monitored": True,
                                "block_site": h in b_set,
                                "apps_monitor_enabled": h in a_set,
                                "block_app": h in ba_set,
                            })
                        for h in a_set:
                            if not h or h in seen_h:
                                continue
                            seen_h.add(h)
                            targets_fb.append({
                                "domain": h,
                                "monitored": False,
                                "block_site": h in b_set,
                                "apps_monitor_enabled": True,
                                "block_app": h in ba_set,
                            })
                        if targets_fb:
                            _apply_targets_from_data({"targets": targets_fb})
                            break
                    elif cf == "chrome_storage_cache.json" and isinstance(c_data, dict) and (
                        c_data.get("cached_sites") or c_data.get("apps_monitor_hosts") or c_data.get("cached_apps_monitor_sites")
                    ):
                        b_set = set(c_data.get("cached_blocked_sites", []) or [])
                        a_set = set(
                            (c_data.get("apps_monitor_hosts") or [])
                            + (c_data.get("cached_apps_monitor_sites") or [])
                        )
                        host_list = list(c_data.get("cached_sites") or [])
                        seen_h = set()
                        targets_fb = []
                        for h in host_list:
                            if not h or h in seen_h:
                                continue
                            seen_h.add(h)
                            targets_fb.append({
                                "domain": h,
                                "monitored": True,
                                "block_site": h in b_set,
                                "apps_monitor_enabled": h in a_set,
                            })
                        for h in a_set:
                            if not h or h in seen_h:
                                continue
                            seen_h.add(h)
                            targets_fb.append({
                                "domain": h,
                                "monitored": False,
                                "block_site": h in b_set,
                                "apps_monitor_enabled": True,
                            })
                        if targets_fb:
                            _apply_targets_from_data({"targets": targets_fb})
                            break
                except Exception:
                    pass
        if not _cached_domains:
            print("[Gateway Proxy] WARNING: target domains empty — monitoring idle until backend targets fetch succeeds.")


_local_payload_applied_at = 0.0


def _apply_local_targets_payload() -> bool:
    """Apply the Targets reply the Guard EXE just saved (targets_payload.json)."""
    global _local_payload_applied_at
    try:
        from guard_platform import data_dir
        fp = os.path.join(data_dir(), "targets_payload.json")
        if not os.path.isfile(fp):
            return False
        with open(fp, "r", encoding="utf-8") as f:
            wrapped = json.load(f)
        if not isinstance(wrapped, dict):
            return False
        fetched_at = float(wrapped.get("fetched_at") or 0)
        data = wrapped.get("data")
        # Only a copy newer than what we already hold, and never an old one.
        if fetched_at <= _local_payload_applied_at or time.time() - fetched_at > 120:
            return False
        if not isinstance(data, dict) or not isinstance(data.get("targets"), list):
            return False
        _apply_targets_from_data(data)
        _local_payload_applied_at = fetched_at
        return True
    except Exception as e:
        print(f"[Gateway Proxy] local targets apply skipped: {e}")
        return False


def _ensure_background_config_refresh() -> None:
    """Poll targets/rules/controls in a daemon thread — never block HTTPS request path.

    1594 targets × sync GET on every request made Monitor/Block feel broken and slow.
    Background ~8s refresh keeps CPU light; /extension/wait still wakes within ~1s on admin edit.
    """
    global _bg_config_refresh_started
    if _bg_config_refresh_started:
        return
    _bg_config_refresh_started = True

    wake = threading.Event()

    def _loop() -> None:
        while True:
            try:
                _refresh_targets_from_backend()
            except Exception as e:
                print(f"[Gateway Proxy] bg targets refresh: {e}")
            try:
                get_guard_rules(force_network=True)
            except Exception as e:
                print(f"[Gateway Proxy] bg rules refresh: {e}")
            try:
                get_control_settings(force_network=True)
            except Exception as e:
                print(f"[Gateway Proxy] bg controls refresh: {e}")
            # Safety-net poll only: _watch_local_policy wakes this within ~1s of any admin
            # edit (Guard version bump). 8s meant ~22 backend calls/min per idle device.
            wake.wait(60.0)
            wake.clear()

    def _watch_local_policy() -> None:
        """Long-poll the Guard agent: an admin edit on the website wakes the refresh in ~1s.

        Works with or without the browser extension. The 5s loop above stays the fallback.
        """
        base = (os.environ.get("GATEWAY_GUARD_LOCAL_BASE") or "").rstrip("/")
        if not base:
            return
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        version = -1
        while True:
            try:
                with opener.open(f"{base}/extension/wait?v={version}&t=20", timeout=30) as resp:
                    data = json.loads(resp.read().decode("utf-8") or "{}")
                new_version = int(data.get("policy_version", version))
                if new_version != version:
                    if version != -1:
                        # Guard already pulled Targets before bumping the version:
                        # apply its local copy now (Block / Unblock in ms), then let
                        # the background loop confirm with the backend.
                        _apply_local_targets_payload()
                        wake.set()
                    version = new_version
                if data.get("uninstalling"):
                    time.sleep(2.0)
            except Exception:
                time.sleep(2.0)

    threading.Thread(target=_loop, name="gateway-config-refresh", daemon=True).start()
    threading.Thread(target=_watch_local_policy, name="gateway-policy-watch", daemon=True).start()

    def _first_pull() -> None:
        try:
            _refresh_targets_from_backend()
        except Exception as e:
            print(f"[Gateway Proxy] first targets pull: {e}")
        try:
            get_guard_rules(force_network=True)
        except Exception as e:
            print(f"[Gateway Proxy] first rules pull: {e}")
        try:
            get_control_settings(force_network=True)
        except Exception as e:
            print(f"[Gateway Proxy] first controls pull: {e}")

    # Immediate first pull — targets + rules + controls (avoid empty-regex cold start).
    threading.Thread(target=_first_pull, name="gateway-config-first-pull", daemon=True).start()


def get_target_domains() -> dict:
    """
    Instant in-memory Target map (Monitor + Block). Network refresh is background-only.
    Never blocks the HTTPS/predict path on a slow /targets API.
    """
    _ensure_background_config_refresh()
    # Cold start: kick a background pull; do not wait (predict uses cache / empty briefly).
    if _domains_fetched_at <= 0 and not _cached_domains:
        threading.Thread(
            target=lambda: _refresh_targets_from_backend(),
            name="gateway-targets-cold-pull",
            daemon=True,
        ).start()
    with _cache_lock:
        return dict(_cached_domains)


def target_platform_name(platform: str, domain: str) -> str:
    """The name the admin gave the Target, so every kind of log row shows a site the same way."""
    try:
        return detect_target(domain or "")[2] or platform
    except Exception:
        return platform


def get_target_host_role(domain: str) -> str:
    """Return admin host_role for a monitored domain: ui | chat | file | \"\" (auto).

    Looks up the matched target domain and falls back to the longest matching
    parent/apex role from the cache (related-host families).
    """
    get_target_domains()
    d = _normalize_domain(domain)
    if not d:
        return ""
    with _cache_lock:
        roles = dict(_cached_roles)
    if d in roles:
        return roles[d] or ""
    best_len = -1
    best_role = ""
    for key, role in roles.items():
        k = _normalize_domain(key)
        if not k:
            continue
        if d == k or d.endswith("." + k):
            if len(k) > best_len:
                best_len = len(k)
                best_role = role or ""
    return best_role


def canonical_target_domain(domain: str) -> str:
    """Resolve subdomains (e.g. ab.chatgpt.com, ws.chatgpt.com) to primary root target domain (chatgpt.com)."""
    d = _normalize_domain(domain)
    if not d:
        return ""
    with _cache_lock:
        all_targets = list(_cached_domains.keys()) + list(_cached_blocked.keys())
    # Sort candidate parents by shortest length first (e.g. chatgpt.com before ab.chatgpt.com)
    for parent in sorted(set(all_targets), key=len):
        pn = _normalize_domain(parent)
        if pn and d != pn and d.endswith("." + pn):
            return pn
    # A Target that is itself a sub-domain (gemini.google.com, aistudio.google.com,
    # chat.openai.com, copilot.microsoft.com, chat.mistral.ai …) is its OWN root. Collapsing it
    # to the registrable domain (google.com) made every later "is this host monitored?" check
    # fail, so prompts on those Targets were silently skipped by the proxy.
    for parent in all_targets:
        if _normalize_domain(parent) == d:
            return d
    # Fallback: if domain has >2 labels, return the main domain part
    parts = d.split(".")
    if len(parts) > 2 and parts[-2] not in ("co", "com", "org", "gov", "edu", "net", "ac"):
        return ".".join(parts[-2:])
    return d


def detect_site_block(host: str) -> tuple[bool, str, str]:
    """Return (blocked, domain, platform) for the client bound on this thread.

    Website Block (block_site) and Target Apps Block (block_app) are independent:
      * browser traffic  -> only block_site applies
      * desktop app      -> only block_app applies
    Blocking the ChatGPT app never blocks chatgpt.com in Chrome, and vice versa.
    """
    get_target_domains()  # ensure bg refresh + memory maps
    host_lower = _normalize_domain(host)
    if not host_lower:
        return False, "", ""
    is_app = False
    try:
        _ccm = globals().get("classify_client_monitor")
        if callable(_ccm):
            _canon = canonical_target_domain(host_lower) or host_lower
            is_app = _ccm(_canon) == "app"
    except Exception:
        is_app = False
    # Gemini Ask panel (Chrome) has its own Block — website Block never locks it, and vice versa.
    is_ask = False
    if not is_app:
        try:
            _tls = globals().get("_client_ua_tls")
            is_ask = str(getattr(_tls, "gemini_surface", "") or "") == "ask"
        except Exception:
            is_ask = False
    with _cache_lock:
        if is_app:
            blocked_map = dict(_cached_blocked_apps)
        elif is_ask:
            blocked_map = dict(_cached_blocked_ask)
        else:
            blocked_map = dict(_cached_blocked)

    # 1. Direct or subdomain match against any blocked domain:
    for domain, platform in sorted(blocked_map.items(), key=lambda x: len(x[0])):
        d = _normalize_domain(domain)
        if not d:
            continue
        # Host = Target or subdomain of Target only (never reverse).
        if host_lower == d or host_lower.endswith("." + d):
            canon = canonical_target_domain(domain) or domain
            return True, canon, platform

    # No "family" spill-over: families group targets for upload-cache sharing only.
    # Blocking gemini.google.com must never block google.com / Gmail (extension parity).
    return False, "", ""


SITE_STATUS_PATH = "/__yp_raksha/site_status"

# Runs on the proxy block page. Asks the SAME origin (this request goes back through the
# proxy, which answers it from its own Block list) — no http://127.0.0.1 call, so no
# CORS / mixed-content / Local Network Access prompt, and no reload loop: it reloads only
# once the proxy itself has stopped blocking the site.
SITE_WATCH_JS = """(function(){
  try { if (window.__ypRakshaSiteWatch || window.top !== window) return; window.__ypRakshaSiteWatch = true; } catch (e) { return; }
  var misses = 0, busy = false;
  function mayReload() {
    try {
      var now = Date.now(), k = "__yp_raksha_site_reloads";
      var a = JSON.parse(sessionStorage.getItem(k) || "[]").filter(function (t) { return now - t < 30000; });
      if (a.length >= 6) return false;
      a.push(now); sessionStorage.setItem(k, JSON.stringify(a));
    } catch (e) {}
    return true;
  }
  // Answered by the local proxy (never the real site), so a fast poll is cheap:
  // Unblock opens the page within ~0.4s of Guard learning it.
  function schedule() { if (misses < 120) setTimeout(tick, misses >= 5 ? 2000 : 400); }
  function tick() {
    if (busy) return; busy = true;
    fetch("/__yp_raksha/site_status?t=" + Date.now(), { cache: "no-store", credentials: "omit" })
      .then(function (r) { if (!r.ok) throw new Error("status"); return r.json(); })
      .then(function (d) {
        misses = 0;
        if (d && d.blocked === false && mayReload()) { location.reload(); return; }
      })
      .catch(function () { misses++; })
      .then(function () { busy = false; schedule(); });
  }
  document.addEventListener("visibilitychange", function () { if (document.visibilityState === "visible" && !busy) tick(); });
  schedule();
})();"""


BLOCK_EVENT_PATH = "/__yp_raksha/blocked"
_last_block_at: dict[str, float] = {}


def _block_key(host: str) -> str:
    h = _normalize_domain(host or "")
    try:
        hit, canon, _plat = detect_target(h)
        if hit and canon:
            return _normalize_domain(canon)
    except Exception:
        pass
    return h


def note_guard_block(host: str) -> None:
    """Remember when Guard blocked a Send for this site (page helper clears the box)."""
    try:
        now = time.time()
        _last_block_at[_block_key(host)] = now
        if len(_last_block_at) > 500:
            _last_block_at.clear()
    except Exception:
        pass


def is_block_event_request(flow: http.HTTPFlow) -> bool:
    try:
        path = (flow.request.path or "").split("?", 1)[0]
        return path == BLOCK_EVENT_PATH and (flow.request.method or "").upper() in ("GET", "HEAD")
    except Exception:
        return False


def make_block_event_response(flow: http.HTTPFlow) -> None:
    """Last Guard block time for this site — asked by the page helper on its own origin."""
    import json as _json
    at = _last_block_at.get(_block_key(flow.request.pretty_host or ""), 0.0)
    flow.response = http.Response.make(
        200,
        _json.dumps({"at": at}).encode("utf-8"),
        {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"},
    )


def is_site_status_request(flow: http.HTTPFlow) -> bool:
    try:
        path = (flow.request.path or "").split("?", 1)[0]
        return path == SITE_STATUS_PATH and (flow.request.method or "").upper() in ("GET", "HEAD")
    except Exception:
        return False


def make_site_status_response(flow: http.HTTPFlow) -> None:
    """Live Block state for this host, from the same map the proxy enforces with."""
    import json as _json
    try:
        blocked, _d, _p = detect_site_block(flow.request.pretty_host or "")
    except Exception:
        blocked = True  # unknown → keep the block page up, never open the site by mistake
    flow.response = http.Response.make(
        200,
        _json.dumps({"blocked": bool(blocked)}).encode("utf-8"),
        {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"},
    )


def make_site_blocked_response(flow: http.HTTPFlow, domain: str, platform: str) -> None:
    # Same HTML/copy as extension content.js renderBlockedPage — keep EXE + extension identical.
    display_host = _normalize_domain(domain) or (platform or "this website").strip() or "this website"
    accept = (flow.request.headers.get("accept") or "").lower()
    content_type = (flow.request.headers.get("content-type") or "").lower()
    sec_dest = (flow.request.headers.get("sec-fetch-dest") or "").lower()
    method = (flow.request.method or "").upper()
    is_doc = sec_dest in ("document", "nested-document", "frame", "iframe") or (
        not sec_dest and "text/html" in accept and method in ("GET", "HEAD")
    )
    msg = f"Access to {display_host} is blocked by your organization's security policy."
    if not is_doc and ("application/json" in accept or "application/json" in content_type or method in ("POST", "PUT", "PATCH")):
        import json as _json
        json_body = _json.dumps({
            "error": {
                "message": msg,
                "type": "access_denied",
                "code": "site_blocked",
            }
        })
        flow.response = http.Response.make(
            403,
            json_body.encode("utf-8"),
            {
                "Content-Type": "application/json; charset=utf-8",
                "Cache-Control": "no-store",
                "X-Gateway-Blocked": "site",
            },
        )
        return

    # Escape for HTML text nodes / attributes
    safe_host = (
        display_host.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )
    body = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>Blocked by YP-Raksha</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0b1220; color: #e2e8f0; display: flex; align-items: center; justify-content: center; min-height: 100vh; padding: 20px; }}
    .card {{ max-width: 540px; width: 100%; padding: 36px 32px; border: 1px solid #334155; border-radius: 14px; background: #111827; text-align: center; box-shadow: 0 20px 40px rgba(0,0,0,0.6); }}
    .icon {{ width: 56px; height: 56px; margin: 0 auto 16px; background: rgba(239, 68, 68, 0.15); border: 2px solid #ef4444; border-radius: 50%; display: flex; align-items: center; justify-content: center; color: #ef4444; font-size: 26px; font-weight: bold; }}
    h1 {{ margin: 0 0 12px; font-size: 22px; color: #f87171; font-weight: 700; }}
    p {{ margin: 0 0 10px; line-height: 1.6; color: #cbd5e1; font-size: 14px; }}
    code {{ background: #1e293b; color: #93c5fd; padding: 3px 8px; border-radius: 5px; font-size: 13px; font-weight: 600; word-break: break-all; }}
    .footer {{ margin-top: 24px; padding-top: 16px; border-top: 1px solid #1e293b; font-size: 12px; color: #64748b; }}
  </style>
  <script>{SITE_WATCH_JS}</script>
</head>
<body>
  <div class="card">
    <div class="icon">✕</div>
    <h1>Website Blocked by YP-Raksha</h1>
    <p>Access to <code>{safe_host}</code> is blocked by your organization's security policy.</p>
    <div class="footer">YP-Raksha Enterprise Security</div>
  </div>
</body>
</html>"""
    flow.response = http.Response.make(
        403,
        body.encode("utf-8"),
        {
            "Content-Type": "text/html; charset=utf-8",
            "Cache-Control": "no-store",
            "X-Gateway-Blocked": "site",
        },
    )


def _host_in(host: str, domains) -> bool:
    h = _normalize_domain(host)
    if not h:
        return False
    for d in domains:
        dn = _normalize_domain(d)
        if dn and (h == dn or h.endswith("." + dn)):
            return True
    return False


def is_ask_monitor_enabled(host: str) -> bool:
    """Gemini Ask (Chrome side panel) Monitor toggle — independent of website / app."""
    get_target_domains()
    with _cache_lock:
        s = set(_cached_ask_monitor)
    return _host_in(host, s)


def is_web_monitored(host: str) -> bool:
    """Website (browser tab) Monitor toggle only."""
    get_target_domains()
    with _cache_lock:
        s = set(_cached_web_monitored)
    return _host_in(host, s)


def is_monitored_ai_site(host: str) -> tuple[bool, str, str]:
    """Browser Target Monitored / site-block map only — never Apps-Monitor-only hosts.

    Apps Monitor ON alone must not make gemini.google.com / chatgpt.com browser tabs
    look "monitored". Desktop traffic uses is_apps_monitor_enabled() + classify=app.
    """
    get_target_domains()
    host_lower = _normalize_domain(host)
    if not host_lower:
        return False, "", ""
    with _cache_lock:
        domains_map = dict(_cached_domains)
        families = dict(_cached_families)

    for domain, platform in sorted(domains_map.items(), key=lambda x: len(x[0])):
        d = _normalize_domain(domain)
        if not d:
            continue
        if host_lower == d or host_lower.endswith("." + d):
            canon = canonical_target_domain(domain) or domain
            return True, canon, platform or canon

    for domain, platform in domains_map.items():
        fam = families.get(domain) or set()
        for f in fam:
            fd = _normalize_domain(f)
            if fd and (host_lower == fd or host_lower.endswith("." + fd)):
                canon = canonical_target_domain(domain) or domain
                return True, canon, platform or canon

    return False, "", ""


_last_ext_status = "unknown"
_last_ext_status_checked_at = 0.0


def _live_extension_copy_status(data_dir_path: str):
    """True if any copy owns predict (Connected), False if all Off/removed,
    None when the per-copy list is missing/unreadable (keep the old sticky rule).

    Browser quit keeps status ``connected`` in JSON — that still means extension-owned
    predict when the browser reopens; while closed MitM has no Chrome traffic anyway.
    Stale ``connected`` while browser is open and silent is treated as Off (manual disable).
    """
    try:
        # Prefer agent snapshot (browser_open / live-aware) when Guard Python is available.
        try:
            import agent_ext_instances as _inst

            rows = _inst.snapshot()
            if rows:
                # Own predict only while a copy is Connected AND recently pinging,
                # or Connected with browser closed (sticky — no traffic anyway).
                for r in rows:
                    st = str((r or {}).get("status") or "").lower()
                    if st != "connected":
                        continue
                    if r.get("live") or not r.get("browser_open"):
                        return True
                if any(str((r or {}).get("status") or "").lower() == "off" for r in rows):
                    return False
                if all(str((r or {}).get("status") or "").lower() == "uninstalled" for r in rows):
                    return False
                # Connected rows exist but silent while browser open → MitM owns now.
                return False
        except Exception:
            pass
        with open(os.path.join(data_dir_path, "extension_instances.json"), "r", encoding="utf-8") as f:
            rows = json.load(f)
        if not isinstance(rows, dict) or not rows:
            return None
        now = time.time()
        any_live_connected = False
        any_off = False
        for r in rows.values():
            st = str((r or {}).get("status") or "").lower()
            if st == "off":
                any_off = True
            elif st == "connected":
                last = float((r or {}).get("last_seen") or 0)
                # File fallback has no process scan — require a fresh ping (~6s).
                if last and now - last < 6.0:
                    any_live_connected = True
        if any_live_connected:
            return True
        if any_off:
            return False
        # Stale connected-only JSON without fresh pings → treat as Off for MitM.
        if any(str((r or {}).get("status") or "").lower() == "connected" for r in rows.values()):
            return False
        return None
    except Exception:
        return None


def is_guard_extension_active() -> bool:
    """True when extension owns browser prompt predict / in-page UX.

    Chrome/Safari close ≠ Off. Off only from manual disable; Uninstall from remove.
    Extension ON → extension predicts; OFF → Guard MitM predicts within ~1s.
    """
    global _last_ext_status, _last_ext_status_checked_at
    now = time.time()
    # Short cache so Off → MitM predict flips in the same second as the website.
    if now - _last_ext_status_checked_at < 0.25:
        return _last_ext_status == "connected"
    _last_ext_status_checked_at = now

    try:
        from guard_platform import data_dir
        d = data_dir()
        if os.path.isfile(os.path.join(d, "extension_uninstalled.flag")):
            _last_ext_status = "uninstalled"
            return False
        seen_file = os.path.join(d, "extension_last_seen.txt")
        if os.path.isfile(seen_file):
            with open(seen_file, "r", encoding="utf-8") as f:
                content = f.read().strip()
            if content == "uninstalled":
                _last_ext_status = "uninstalled"
                return False
            if content in ("disconnected", "off", "disabled"):
                live = _live_extension_copy_status(d)
                if live is True:
                    # Live ping after Off marker → heal to Connected.
                    _last_ext_status = "connected"
                    return True
                _last_ext_status = "off"
                return False
            if content in ("installed", "install", "not_connected"):
                _last_ext_status = "installed"
                return False
            try:
                float(content)  # paired timestamp → sticky connected
            except (ValueError, TypeError):
                _last_ext_status = "installed"
                return False
            # Sticky timestamp + live per-copy list (browser_open aware).
            live = _live_extension_copy_status(d)
            if live is not None:
                _last_ext_status = "connected" if live else "off"
                return live
            _last_ext_status = "connected"
            return True
    except Exception:
        pass
    _last_ext_status = "installed"
    return False


def get_guard_extension_status_cached() -> str:
    """Return last known extension status string (connected/off/uninstalled/installed)."""
    is_guard_extension_active()
    return _last_ext_status or "installed"


def extension_gate_enforced() -> bool:
    """True when Target AI page navigations must require a live extension.

    Default OFF (EXE enforces without the extension). Set GATEWAY_REQUIRE_BROWSER_EXTENSION=1 to require it
    (force-install policy still applies). During EXE-first pair grace, allow pages
    unless the extension was explicitly turned off / uninstalled.
    """
    # Default OFF: without the extension the EXE itself enforces (proxy prompts/uploads/
    # downloads/site block + agent clipboard/screenshot/drag-drop), so Target pages are
    # not locked behind an "Extension Required" screen. Set =1 to require the extension.
    raw = str(os.environ.get("GATEWAY_REQUIRE_BROWSER_EXTENSION", "0") or "0").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    return True


def should_block_for_missing_extension() -> bool:
    """Never block employee laptop UI for Off/Remove — status is website-only via heartbeat."""
    return False


def make_extension_required_response(flow: http.HTTPFlow, domain: str, platform: str) -> None:
    """No-op: Off/Remove status is website-only — never show employee laptop interstitials."""
    return


def _normalize_rule_action(action) -> str:
    """Canonical rule action: BLOCK / REDACT / WARN / ALLOW (unknown fails safe to BLOCK)."""
    a = str(action or "").strip().upper()
    if a in ("REDACT", "REDACTED", "MASK", "MASKED"):
        return "REDACT"
    if a in ("WARN", "WARNED", "WARNING", "ALERT"):
        return "WARN"
    if a in ("ALLOW", "ALLOWED", "PASS", "PASSTHROUGH", "LOG", "LOG_ONLY"):
        return "ALLOW"
    return "BLOCK"


def get_guard_rules(force_network: bool = False) -> list:
    """
    Fetch active DLP guard rules from Gateway backend.
    Request path: memory only. Background thread uses force_network=True.
    Never falls back to hardcoded patterns.
    """
    global _cached_rules, _cached_rule_catalog, _cached_has_ai_bot, _rules_fetched_at, _rules_fetch_ok
    global _rules_refresh_inflight
    _ensure_background_config_refresh()
    if not force_network and _rules_fetched_at > 0:
        return _cached_rules
    if not GATEWAY_BACKEND_URL:
        return _cached_rules

    # Single-flight: first-pull + bg loop + cold paths must not pile /rules GETs.
    with _rules_refresh_lock:
        if _rules_refresh_inflight:
            return _cached_rules
        if not force_network and _rules_fetched_at > 0:
            return _cached_rules
        _rules_refresh_inflight = True
    try:
        return _get_guard_rules_unlocked()
    finally:
        with _rules_refresh_lock:
            _rules_refresh_inflight = False


def _get_guard_rules_unlocked() -> list:
    global _cached_rules, _cached_rule_catalog, _cached_has_ai_bot, _rules_fetched_at, _rules_fetch_ok
    data = _fetch_json(f"{GATEWAY_BACKEND_URL}/api/browser-ai/rules?{_agent_governance_qs()}")
    if data is None:
        data = _fetch_json(f"{GATEWAY_BACKEND_URL}/api/browser-ai/rules")
    if data is not None:
        rules = data.get("rules", [])
        compiled = []
        catalog: dict[str, dict] = {}
        # Top-level flag from lite API, else detect from rows
        has_ai_bot = bool(data.get("has_ai_bot"))
        for r in rules:
            # Agent lite always sends active=true; full API may include inactive.
            if "active" in r and not r.get("active", False):
                continue
            name = (r.get("name") or "").strip()
            rule_type = str(r.get("rule_type") or "regex").strip().lower()
            action = _normalize_rule_action(r.get("action"))
            if name:
                catalog[name] = {
                    "name": name,
                    "rule_type": rule_type,
                    "action": action,
                    "warning_message": (r.get("warning_message") or "").strip(),
                    "pattern": (r.get("pattern") or "").strip(),
                }
            if rule_type == "ai_bot":
                has_ai_bot = True
            pattern = (r.get("pattern") or "").strip()
            if not pattern or action == "ALLOW":
                continue
            try:
                compiled.append({
                    "name": name or "Unknown Rule",
                    "pattern": pattern,
                    "regex": _compile_guard_regex(pattern),
                    "action": action,
                    "severity": r.get("severity", "HIGH"),
                    "warning_message": (r.get("warning_message") or "").strip(),
                })
            except Exception as e:
                # One bad pattern must not stop the whole rule refresh.
                print(f"[Gateway Proxy] WARNING: invalid regex skipped | {name!r} | {e}")
        with _cache_lock:
            _cached_rules = compiled
            _cached_rule_catalog = catalog
            _cached_has_ai_bot = has_ai_bot
            _rules_fetch_ok = True
            _rules_fetched_at = time.time()
        print(f"[Gateway Proxy] Refreshed {len(compiled)} regex rules, {len(catalog)} active rules from backend.")
        return _cached_rules

    # Backend down: fallback to rules_cache.json or chrome_storage_cache.json
    if not _cached_rules:
        from guard_platform import data_dir
        for rf in ("rules_cache.json", "chrome_storage_cache.json"):
            fp = os.path.join(data_dir(), rf)
            if os.path.isfile(fp):
                try:
                    with open(fp, "r", encoding="utf-8") as f:
                        c_rules_data = json.load(f)
                    r_list = c_rules_data if isinstance(c_rules_data, list) else c_rules_data.get("cached_rules", [])
                    if isinstance(r_list, list) and r_list:
                        compiled = []
                        catalog = {}
                        for r in r_list:
                            if not isinstance(r, dict) or r.get("active") is False:
                                continue
                            name = (r.get("name") or "").strip()
                            pattern = (r.get("pattern") or "").strip()
                            action = _normalize_rule_action(r.get("action"))
                            if not pattern or action == "ALLOW":
                                continue
                            try:
                                compiled.append({
                                    "name": name or "Unknown Rule",
                                    "pattern": pattern,
                                    "regex": _compile_guard_regex(pattern),
                                    "action": action,
                                    "severity": r.get("severity", "HIGH"),
                                    "warning_message": (r.get("warning_message") or "").strip(),
                                })
                                catalog[name] = {"name": name, "rule_type": "regex", "action": action, "warning_message": (r.get("warning_message") or "").strip(), "pattern": pattern}
                            except Exception:
                                pass
                        if compiled:
                            with _cache_lock:
                                _cached_rules = compiled
                                _cached_rule_catalog = catalog
                                _rules_fetch_ok = True
                                _rules_fetched_at = time.time()
                            print(f"[Gateway Proxy] Loaded {len(compiled)} offline cached DLP rules.")
                            return _cached_rules
                except Exception:
                    pass
    if not _cached_rules and not _rules_fetch_ok:
        print("[Gateway Proxy] WARNING: guard rules empty — regex DLP idle until backend rules fetch succeeds.")
    return _cached_rules


def has_ai_bot_rules() -> bool:
    # AI Guard Bot rules are retired. Live traffic is checked against the Guard Rules by pattern
    # and, when Browser Settings enable_ollama_inspection is ON, by meaning (Ollama).
    return False


def _prompt_decision_key(domain: str, prompt: str) -> str:
    return f"{(domain or '').strip().lower()}|{(prompt or '').strip().lower()}"


def remember_guard_decision(domain: str, prompt: str, decision: tuple) -> None:
    key = _prompt_decision_key(domain, prompt)
    with _dedupe_lock:
        _recent_decisions[key] = (time.time(), decision)
        # Bound memory
        if len(_recent_decisions) > 4000:
            cutoff = time.time() - BLOCK_DEDUPE_TTL
            dead = [k for k, (ts, _) in _recent_decisions.items() if ts < cutoff]
            for k in dead[:2000]:
                _recent_decisions.pop(k, None)


def get_remembered_guard_decision(domain: str, prompt: str, ttl: float = REPEAT_SEND_GAP) -> tuple | None:
    key = _prompt_decision_key(domain, prompt)
    with _dedupe_lock:
        item = _recent_decisions.get(key)
    if not item:
        return None
    ts, decision = item
    if time.time() - ts > ttl:
        return None
    return decision


def clear_domain_prompt_caches(domain: str) -> None:
    """Drop remembered prompt decisions for a host when its site/app closes."""
    host = _normalize_domain(domain or "")
    if not host:
        return
    aliases = {host}
    try:
        from uploads_detect import upload_domain_aliases

        aliases |= set(upload_domain_aliases(host) or [])
    except Exception:
        pass
    prefixes = tuple(f"{a}|" for a in aliases if a)
    if not prefixes:
        return
    with _dedupe_lock:
        dead = [k for k in _recent_decisions if any(str(k).startswith(p) for p in prefixes)]
        for k in dead:
            _recent_decisions.pop(k, None)
    try:
        rp = globals().get("_recent_prompts")
        if isinstance(rp, dict):
            with _dedupe_lock:
                for k in [k for k in list(rp.keys()) if any(str(k).startswith(p) for p in prefixes)]:
                    rp.pop(k, None)
    except Exception:
        pass


_consumed_eval_ids: set[str] = set()
_consumed_eval_sigs: set[str] = set()
_consumed_evals_lock = threading.Lock()


def consume_extension_eval_id(eval_id: str) -> None:
    """Record that this evaluation ID was consumed by the proxy."""
    if eval_id:
        with _consumed_evals_lock:
            _consumed_eval_ids.add(str(eval_id).strip())


_EXT_RENAME_CLAIMS: dict = {}  # (record time, extension file) -> proxy file it already covered


_MASK_RUN_RE = re.compile(r"(x{3,}|\*{3,})")
_MASK_ANY_RE = re.compile(r"(x+|\*+)")


def _masked_prompt_matches(wire_p: str, original_p: str) -> bool:
    """True when wire_p is original_p with some characters masked as XXX / *** runs.

    Both inputs are already whitespace-normalised and lower-cased (X → x).
    """
    if not wire_p or not original_p or not _MASK_RUN_RE.search(wire_p):
        return False
    if len(wire_p) != len(original_p):
        # Previews are capped (100 chars) — compare the common prefix only when capped.
        n = min(len(wire_p), len(original_p))
        if n < 100:
            return False
        wire_p, original_p = wire_p[:n], original_p[:n]
    # Masks can be split by spaces ("4573 47xx xxxx") — once a 3+ run proves masking,
    # every x/* run is a wildcard (a real "x" in the original still matches ".").
    parts = _MASK_ANY_RE.split(wire_p)
    pattern = "".join(
        (".{%d}" % len(seg)) if _MASK_ANY_RE.fullmatch(seg) else re.escape(seg)
        for seg in parts
        if seg
    )
    try:
        return re.fullmatch(pattern, original_p, flags=re.S) is not None
    except re.error:
        return False


_TEXT_EVAL_CLAIMS: dict = {}
_TEXT_EVAL_CLAIMS_LOCK = threading.Lock()


def _text_eval_claim_ok(item: dict) -> bool:
    """One Guard/extension eval record covers ONE text send.

    The first proxy request that matches the record claims it; further requests of the SAME send
    (prepare + conversation, retries) arrive within REPEAT_SEND_GAP and still match. The same prompt
    arriving later is a new send (user re-typed it ~1 s later) → False, so it is evaluated and
    logged instead of being skipped as "already handled by the extension / Guard".
    """
    try:
        # logged / phase=send still covers only ONE send. A later identical prompt is a
        # new Send and must be evaluated and logged again.
        key = (
            round(float(item.get("time") or 0), 3),
            str(item.get("host") or ""),
            str(item.get("eval_id") or item.get("id") or ""),
        )
        now = time.monotonic()
        with _TEXT_EVAL_CLAIMS_LOCK:
            first = _TEXT_EVAL_CLAIMS.get(key)
            if first is None:
                if len(_TEXT_EVAL_CLAIMS) > 500:
                    # Prune stale claims — do not clear the whole map under burst load.
                    cutoff = now - max(5.0, float(REPEAT_SEND_GAP) * 4)
                    dead = [k for k, ts in _TEXT_EVAL_CLAIMS.items() if ts < cutoff]
                    for k in dead:
                        _TEXT_EVAL_CLAIMS.pop(k, None)
                    if len(_TEXT_EVAL_CLAIMS) > 500:
                        oldest = sorted(_TEXT_EVAL_CLAIMS.items(), key=lambda kv: kv[1])[:250]
                        for k, _ in oldest:
                            _TEXT_EVAL_CLAIMS.pop(k, None)
                _TEXT_EVAL_CLAIMS[key] = now
                return True
            return (now - first) <= REPEAT_SEND_GAP
    except Exception:
        return True


_IMG_EXT_FAMILY = ("png", "jpg", "jpeg", "webp", "heic", "heif", "gif", "bmp", "tif", "tiff", "avif")


def _norm_fname(n: str) -> str:
    """Compare-safe file name: NBSP/NNBSP (Screenshot "9.14.03<U+202F>AM") -> space, no zero-width, lowercase."""
    t = re.sub(r"[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]", "", str(n or ""))
    t = re.sub(r"[\u00A0\u2007\u2009\u202F]", " ", t)
    return " ".join(t.split()).lower().strip()


def _fname_ext(n: str) -> str:
    m = re.search(r"\.([a-z0-9]{1,8})$", _norm_fname(n))
    return m.group(1) if m else ""


def _fname_stem(n: str) -> str:
    return re.sub(r"\.[a-z0-9]{1,8}$", "", _norm_fname(n)).strip()


def _same_file_family(a: str, b: str) -> bool:
    """Same file after a site converted it (png -> jpg / heic -> jpeg): same stem, both images."""
    sa, sb = _fname_stem(a), _fname_stem(b)
    if not sa or sa != sb:
        return False
    ea, eb = _fname_ext(a), _fname_ext(b)
    return ea == eb or (ea in _IMG_EXT_FAMILY and eb in _IMG_EXT_FAMILY)


def looks_like_file_name_prompt(prompt: str) -> bool:
    """A "prompt" that is only a file name (Gemini ProcessFile upload body)."""
    t = _norm_fname(prompt)
    return bool(t) and len(t) <= 260 and "\n" not in t and bool(re.search(r"\.[a-z0-9]{2,5}$", t))


def is_recent_extension_file_name(domain: str, prompt: str) -> bool:
    """True when `prompt` is just the name of a file the extension evaluated in the last 60 s.

    Such a "prompt" is the upload request, not a user message: never its own Prompt Log row,
    whatever the verdict (the Send row already carries the file).
    """
    try:
        if not looks_like_file_name_prompt(prompt):
            return False
        clean_d = (domain or "").lower().strip(".")
        if clean_d.startswith("www."):
            clean_d = clean_d[4:]
        if sys.platform == "win32":
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        elif sys.platform == "darwin":
            base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
        else:
            base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        now = time.time()
        for cp in (
            os.path.join(base, "Gateway", "Guard", "recent_extension_evals.json"),
            os.path.join(base, "YP", "Raksha", "recent_extension_evals.json"),
        ):
            if not os.path.isfile(cp):
                continue
            try:
                with open(cp, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                continue
            for item in (data if isinstance(data, list) else []):
                if not isinstance(item, dict) or now - float(item.get("time") or 0) > 60.0:
                    continue
                ih = (item.get("host") or "").lower().strip(".")
                if ih.startswith("www."):
                    ih = ih[4:]
                if not (clean_d == ih or clean_d.endswith("." + ih) or ih.endswith("." + clean_d)):
                    continue
                for f in (item.get("files") or []):
                    if _norm_fname(f) == _norm_fname(prompt) or _same_file_family(str(f), prompt):
                        return True
    except Exception:
        pass
    return False


def get_extension_eval_record(domain: str, prompt: str = "", file_name: str = "", eval_id: str = "") -> dict | None:
    """Find recent evaluation record from the browser extension within the last 60 seconds."""
    try:
        clean_eid = (eval_id or "").strip()
        if sys.platform == "win32":
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        elif sys.platform == "darwin":
            base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
        else:
            base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        candidates = [
            os.path.join(base, "Gateway", "Guard", "recent_extension_evals.json"),
            os.path.join(base, "YP", "Raksha", "recent_extension_evals.json"),
        ]
        evals = []
        for cp in candidates:
            if os.path.isfile(cp):
                try:
                    with open(cp, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, list):
                            evals.extend(data)
                except Exception:
                    pass
        # Same-process memory (agent_extension) — covers disk write races and
        # Copilot Sydney/Substrate alias rows that were just recorded.
        try:
            from agent_extension import _RECENT_EXTENSION_EVALS, _RECENT_EXTENSION_EVALS_LOCK

            with _RECENT_EXTENSION_EVALS_LOCK:
                for item in list(_RECENT_EXTENSION_EVALS or []):
                    if isinstance(item, dict):
                        evals.append(item)
        except Exception:
            pass
        if not evals:
            return None
        now = time.time()
        clean_d = (domain or "").lower().strip(".")
        if clean_d.startswith("www."):
            clean_d = clean_d[4:]
        # 1. Match by eval_id if provided
        if clean_eid:
            for item in evals:
                if not isinstance(item, dict):
                    continue
                item_eid = str(item.get("eval_id") or item.get("id") or "").strip()
                if item_eid and item_eid == clean_eid:
                    return item

        # Strip invisible zero-width formatting characters
        p_norm = re.sub(r'[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]', '', prompt or '').replace('\u00A0', ' ')
        p_clean = " ".join(p_norm.strip().split()).lower()[:100]
        fn_clean = _norm_fname(file_name)

        if not p_clean and not fn_clean:
            return None

        for item in reversed(evals):
            if not isinstance(item, dict):
                continue
            item_time = float(item.get("time") or 0)
            is_item_blocked = item.get("is_blocked") or str(item.get("action") or "").lower() == "blocked"
            max_age = 60.0 if is_item_blocked else 30.0
            if now - item_time > max_age:
                continue

            item_host = (item.get("host") or "").lower().strip(".")
            if item_host.startswith("www."):
                item_host = item_host[4:]

            # Exact host or subdomain match, plus target family and desktop app monitor aliases
            hosts_match = (
                clean_d == item_host
                or clean_d.endswith("." + item_host)
                or item_host.endswith("." + clean_d)
            )
            if not hosts_match:
                copilot_family = (
                    "copilot.microsoft.com",
                    "copilot.cloud.microsoft",
                    "copilot.com",
                    "sydney.bing.com",
                    "substrate.office.com",
                    "edgeservices.bing.com",
                    "bing.com",
                    # M365 Copilot Midgard / serverFn hosts (must MitM-pass, not break → 502)
                    "cloud.microsoft",
                    "svc.cloud.microsoft",
                    "onecdn.static.microsoft",
                    "login.microsoftonline.com",
                    "graph.microsoft.com",
                    "my.microsoftpersonalcontent.com",
                    "microsoftpersonalcontent.com",
                    "sharepoint.com",
                )
                cd_is_copilot = any(clean_d == cf or clean_d.endswith("." + cf) for cf in copilot_family)
                ih_is_copilot = any(item_host == cf or item_host.endswith("." + cf) for cf in copilot_family)
                if cd_is_copilot and ih_is_copilot:
                    hosts_match = True
            if not hosts_match and _cached_families:
                fam = _cached_families.get(clean_d) or set()
                if item_host in fam or any(item_host.endswith("." + f) for f in fam):
                    hosts_match = True
            # Desktop EXE evaluates against the Target host (e.g. claude.ai) while the
            # MitM may see a different API host (e.g. api.anthropic.com). When a desktop
            # app monitor is sticky, allow prompt-text match across hosts so Prompt Logs
            # are not doubled (desktop intercept + proxy intercept).
            if not hosts_match:
                try:
                    from guard_platform import is_desktop_monitor_active

                    if is_desktop_monitor_active(clean_d) or is_desktop_monitor_active(item_host):
                        hosts_match = True
                except Exception:
                    pass
            if not hosts_match:
                continue

            item_p_raw = re.sub(r'[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]', '', item.get("preview") or '').replace('\u00A0', ' ')
            item_p = " ".join(item_p_raw.strip().split()).lower()[:100]
            item_files = [_norm_fname(x) for x in (item.get("files") or [])]
            # If the eval record was blocked due to an attached file, but current proxy request has no files (user removed file),
            # do not match the old blocked file record!
            if is_item_blocked and item_files and not fn_clean:
                continue

            # A file row is "handled" only if the extension listed THIS file. Caption text
            # alone matched every file of a multi-file Send (4 files -> 1 logged).
            if p_clean and item_p and not fn_clean:
                p_core = re.sub(r'\[(?:file|extracted file):.*?\]', '', p_clean).strip()
                item_p_core = re.sub(r'\[(?:file|extracted file):.*?\]', '', item_p).strip()
                item_caption = item_p.split(" -- ", 1)[-1].strip() if " -- " in item_p else ""
                matched = (
                    p_clean == item_p
                    or (p_core and item_p_core and p_core == item_p_core)
                    or (item_caption and (p_clean == item_caption or p_clean in item_caption or item_caption in p_clean))
                    or (len(p_clean) >= 4 and p_clean in item_p)
                    or (len(item_p) >= 4 and item_p in p_clean)
                )
                # Extension already Redacted this prompt and re-sent the MASKED text
                # (e.g. "86786XXXXX"). The record keeps the original, so plain text compare
                # misses → proxy logged a 2nd "Allowed" row with the masked text.
                if not matched and str(item.get("action") or "").lower() in ("redacted", "redact"):
                    matched = _masked_prompt_matches(p_clean, item_p)
                # Guard mode Block → full mask & send: the wire carries "XXXXXX" for a prompt
                # Guard already logged as Blocked. Let the masked send through (no 2nd row).
                if not matched and is_item_blocked and not item_files and _masked_prompt_matches(p_clean, item_p):
                    masked_item = dict(item)
                    masked_item["action"] = "Redacted"
                    masked_item["is_blocked"] = False
                    return masked_item
                if matched and _text_eval_claim_ok(item):
                    return item

            if fn_clean:
                # Same basename / type can still be DIFFERENT files (different bytes).
                # Never substring-match ("a.docx" must not eat "a (1).docx").
                # ChatGPT rename of ONE upload (picker "x.docx" → wire "x(2).docx") may
                # share one eval row — but only once per eval file entry (claim).
                def _base(n: str) -> str:
                    prev = None
                    n = (n or "").lower().strip()
                    while prev != n:
                        prev = n
                        n = re.sub(r"(?:\s*\(\d[\d-]*\)|\s*_\d[\d-]*_)(?=\.[a-z0-9]{1,8}$)", "", n)
                    return n.strip()

                def _claim_eval_file(ext_name: str) -> bool:
                    claim_key = (round(float(item.get("time") or 0), 3), (ext_name or "").lower().strip())
                    owner = _EXT_RENAME_CLAIMS.get(claim_key)
                    if owner is None or owner == fn_clean:
                        _EXT_RENAME_CLAIMS[claim_key] = fn_clean
                        if len(_EXT_RENAME_CLAIMS) > 500:
                            _EXT_RENAME_CLAIMS.clear()
                        return True
                    return False

                fn_base = _base(fn_clean)
                file_matched = False
                # 1) Exact name — claim so a sibling rename cannot reuse this eval row.
                for f in item_files:
                    if f and f == fn_clean and _claim_eval_file(f):
                        file_matched = True
                        break
                # 2) Rename of the same eval row only (one claim per listed file).
                if not file_matched and fn_base:
                    for f in item_files:
                        if not f or f == fn_clean or _base(f) != fn_base:
                            continue
                        if _claim_eval_file(f):
                            file_matched = True
                            break
                # 3) Site converted the same upload (png -> jpg, heic -> jpeg): same stem, image family.
                if not file_matched:
                    for f in item_files:
                        if f and _same_file_family(f, fn_clean) and _claim_eval_file(f):
                            file_matched = True
                            break
                if file_matched:
                    return item
    except Exception:
        pass
    return None


def is_already_handled_by_extension(domain: str, prompt: str = "", file_name: str = "", eval_id: str = "") -> bool:
    """True when extension already persisted a real Prompt Log for this Allowed file/prompt.

    Attach-only eval (logged=False / phase=predict) must NOT suppress MitM file
    extract→rules→Prompt Log. Blocked evaluations never short-circuit the proxy.
    """
    rec = get_extension_eval_record(domain, prompt, file_name, eval_id)
    if rec is None:
        return False
    if rec.get("is_blocked") or str(rec.get("action") or "").lower() in (
        "blocked", "block", "verification failed",
    ):
        return False
    # Require a persisted Prompt Log (file check→extract→rules already stored).
    if rec.get("logged") is True or str(rec.get("phase") or "").lower() == "send":
        return True
    # Legacy records without logged/phase: treat text-only Allowed as handled;
    # file names still need MitM to guarantee extract + Prompt Log.
    if (file_name or "").strip():
        return False
    return True


def recent_evals_disk_paths() -> list[str]:
    """Paths where proxy + extension share recent_extension_evals.json."""
    try:
        if sys.platform == "win32":
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        elif sys.platform == "darwin":
            base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
        else:
            base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        return [
            os.path.join(base, "Gateway", "Guard", "recent_extension_evals.json"),
            os.path.join(base, "YP", "Raksha", "recent_extension_evals.json"),
        ]
    except Exception:
        return []


def merge_recent_evals_disk(new_entries: list, *, max_age: float = 60.0) -> None:
    """Atomically merge eval rows into recent_extension_evals.json (proxy + extension)."""
    entries = [e for e in (new_entries or []) if isinstance(e, dict)]
    if not entries:
        return
    paths = recent_evals_disk_paths()
    if not paths:
        return
    now = time.time()
    with _RECENT_EVALS_DISK_LOCK:
        for cp in paths:
            try:
                if cp.endswith("YP/Raksha/recent_extension_evals.json") or cp.endswith(
                    f"YP{os.sep}Raksha{os.sep}recent_extension_evals.json"
                ):
                    if not os.path.isdir(os.path.dirname(cp)):
                        continue
                os.makedirs(os.path.dirname(cp), exist_ok=True)
                evals: list = []
                if os.path.isfile(cp):
                    try:
                        with open(cp, "r", encoding="utf-8") as f:
                            data = json.load(f)
                        if isinstance(data, list):
                            evals = [
                                e for e in data
                                if isinstance(e, dict) and now - float(e.get("time") or 0) < max_age
                            ]
                    except Exception:
                        evals = []
                evals.extend(entries)
                # Cap length so a burst cannot grow the file without bound.
                if len(evals) > 400:
                    evals = evals[-400:]
                tmp = cp + f".tmp.{os.getpid()}"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(evals, f)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except Exception:
                        pass
                os.replace(tmp, cp)
            except Exception:
                try:
                    os.remove(cp + f".tmp.{os.getpid()}")
                except Exception:
                    pass


def record_proxy_eval(domain: str, prompt: str = "", file_name: str = "", is_blocked: bool = False) -> None:
    """Record a proxy-handled prompt or file upload to recent_extension_evals.json so extension does not double-log."""
    try:
        clean_d = (domain or "").lower().strip(".")
        if clean_d.startswith("www."):
            clean_d = clean_d[4:]
        p_clean = " ".join((prompt or "").strip().split())
        fn_clean = (file_name or "").strip()
        now = time.time()
        entry = {
            "host": clean_d,
            "preview": p_clean[:150],
            "files": [fn_clean] if fn_clean else [],
            "time": now,
            "is_blocked": bool(is_blocked),
            "action": "Blocked" if is_blocked else "Allowed",
        }
        merge_recent_evals_disk([entry])
    except Exception:
        pass


# reply_text marker: this "Redacted" decision is really a Block that was masked and sent.
# Same wording as the user-facing HUD headline (guard_platform.GUARD_BLOCK_MASK_HEADLINE).
try:
    from guard_platform import GUARD_BLOCK_MASK_HEADLINE as BLOCK_MASK_NOTICE
except Exception:
    BLOCK_MASK_NOTICE = "Sensitive data hidden - only the masked message was sent."
_BLOCK_MASK_NOTICE_LEGACY = "Sensitive data was blocked and hidden. Only the masked message was sent."
# False = a text BLOCK hard-blocks the prompt (never sent). True = mask-and-send.
# Guard proxy: ON so a UI Enter / Send click on a BLOCK prompt is sent fully masked
# (XXXXXX) and the answer comes back. Keypad Enter is hard-blocked in the desktop agent.
BLOCK_TEXT_MASK_SEND = True


# reply_text marker: a Block forwarded as the "reply with the block message" instruction.
BLOCK_REPLY_NOTICE = "Blocked by YP-Raksha - your message was not sent."


def is_block_reply(reply_text: str) -> bool:
    return (reply_text or "").strip() == BLOCK_REPLY_NOTICE


def is_block_masked_reply(reply_text: str) -> bool:
    t = (reply_text or "").strip()
    if not t:
        return False
    if t in (BLOCK_MASK_NOTICE, _BLOCK_MASK_NOTICE_LEGACY, BLOCK_REPLY_NOTICE):
        return True
    low = t.lower()
    return low.startswith("sensitive data hidden") or low.startswith("sensitive data was blocked and hidden")


def _full_mask_value(m) -> str:
    """Hide every sensitive char of one BLOCK-rule match (613002 -> XXXXXX, PAN -> XXXXXXXXXX)."""
    v = m.group(0)
    # Identifier-like values (PAN ABCDE1234F ...) carry a run of 4+ letters that are secret too.
    if re.search(r"[A-Za-z]{4,}", v):
        return "".join("X" if ch.isalnum() else ch for ch in v)
    if any(ch.isdigit() for ch in v):
        return "".join("X" if ch.isdigit() else ch for ch in v)
    return "".join("X" if ch.isalnum() else ch for ch in v)


def full_mask_prompt(prompt: str) -> tuple[str, bool]:
    """BLOCK-rule values -> fully masked (613002 -> XXXXXX); REDACT-rule values -> the previous
    partial method (mask_sensitive_value). Returns (masked, still_violating_a_block_rule)."""
    out = prompt or ""
    rules = list(get_guard_rules())
    block_rules = [r for r in rules if (r.get("action") or "BLOCK").upper() == "BLOCK" and r.get("regex") is not None]
    redact_rules = [r for r in rules if (r.get("action") or "").upper() == "REDACT" and r.get("regex") is not None]
    for _ in range(6):
        prev = out
        for r in block_rules:
            try:
                out = r["regex"].sub(_full_mask_value, out)
            except Exception:
                continue
        for r in redact_rules:
            try:
                out = r["regex"].sub(lambda m: mask_sensitive_value(m.group(0)), out)
            except Exception:
                continue
        if out == prev:
            break
    still = any(rule_matches_prompt(r, out) for r in block_rules)
    return out, still


# Legacy helpers kept for callers/tests. Product policy: NEVER instruct the model to
# echo a "Blocked by…" line (Gemini Ask / Copilot faux replies). Text BLOCK always
# full-masks sensitive values and shows a Guard warning instead.
_BLOCK_REPLY_FAMILIES = ()


def _block_reply_domain(domain: str) -> bool:
    """Always False — block-as-AI-reply is disabled for every Target Website / App."""
    return False


def block_reply_instruction(rule: str) -> str:
    """Deprecated: do not send this to any model. Kept as a no-op string for imports."""
    r = (rule or "Security Policy").strip()
    return f"[YP-Raksha] Message blocked by rule {r}. Do not send user content."


def _block_as_full_mask(decision: tuple, prompt: str, domain: str = "") -> tuple:
    """Guard policy: a TEXT Block is sent fully masked instead of dropped.

    Same for every Target Website / Target App / Gemini Ask / Copilot:
    Blocked -> ("Redacted", masked, reply=BLOCK_MASK_NOTICE) so the wire rewrite runs.
    That rewrite is fail-closed (miss -> request blocked), so the original never leaves.
    Site / corporate / file / upload blocks and anything we cannot fully mask stay hard Blocks.
    _fwd of a Block found by Ollama already hides the values no pattern can (a PIN in words).
    Never uses block_reply_instruction (no faux in-chat "blocked msg" AI replies).
    """
    if not BLOCK_TEXT_MASK_SEND:
        return decision
    try:
        allowed, rule, action, fwd, msg = decision
    except Exception:
        return decision
    if allowed and str(action or "").lower() != "blocked":
        return decision
    if str(action or "").lower() in ("bot answered", "replied"):
        return decision
    # Only a BLOCK rule of the admin can be masked; site / corporate / file / upload policy
    # blocks are not in the rule catalog and stay hard Blocks.
    cat = (_cached_rule_catalog or {}).get(str(rule or "").strip()) or {}
    is_regex_block = (
        bool(prompt)
        and bool(rule)
        and cat.get("action") == "BLOCK"
        and cat.get("rule_type", "regex") == "regex"
        and (bool(cat.get("pattern")) or bool(fwd and fwd != prompt))
    )
    if not is_regex_block:
        return decision
    try:
        masked, still = full_mask_prompt(fwd or prompt)
    except Exception:
        return decision
    if still or not masked or masked == prompt:
        return decision
    host = (domain or "").strip() or "-"
    print(f"[Gateway Proxy] BLOCK->MASK forward | {host} | rule={rule} | chars={len(masked)}")
    return True, rule, "Redacted", masked, BLOCK_MASK_NOTICE


def evaluate_prompt_coalesced(
    platform: str, domain: str, prompt: str, client_ip: str, url: str, method: str,
) -> tuple[bool, str, str, str, str]:
    """Prompt decision + Guard 'Block → full mask & send' conversion (see _block_as_full_mask)."""
    dec = _evaluate_prompt_coalesced_raw(platform, domain, prompt, client_ip, url, method)
    conv = _block_as_full_mask(dec, prompt, domain)
    if conv is not dec:
        try:
            remember_guard_decision(domain, prompt, conv)
        except Exception:
            pass
        # Prompt Log must show Redacted (not Allowed/Blocked) when Block → mask ran.
        try:
            if str(conv[2] or "").lower().startswith("redact"):
                log_prompt_async(
                    platform, domain, prompt, client_ip, url, method, decision=conv,
                )
        except Exception:
            pass
    return conv


def _blocked_eval_is_masked_send(prompt: str, eval_rec: dict, local) -> bool:
    """Extension Block-as-mask: the client already logged "Blocked" and re-sent the text with the
    value masked (XXXXXX). That masked text must pass (else Gemini hangs on a 403 forever).
    Safe only when: text-only record, wire text shows a mask run, and local rules no longer block it.
    """
    try:
        if eval_rec.get("files"):
            return False
        if local is not None and (not local[0] or str(local[2] or "").lower() == "blocked"):
            return False
        return bool(_MASK_RUN_RE.search((prompt or "").lower()))
    except Exception:
        return False


def _ext_eval_wait_seconds() -> float:
    """Max time MitM yields for extension page_hook before owning Target Domain predict.

    Default 0.35s — enough to dedupe Prompt Logs when the extension is live, short
    enough that sticky Connected + missing eval cannot time out browser Sends.
    Override with GATEWAY_EXT_EVAL_WAIT (capped 0.05–1.2).
    """
    try:
        raw = float(os.getenv("GATEWAY_EXT_EVAL_WAIT", "0.35") or "0.35")
    except Exception:
        raw = 0.35
    return max(0.05, min(raw, 1.2))


def _poll_extension_eval(domain: str, prompt: str):
    """Peek for extension/desktop eval. Extension Off → near-instant; ON → short poll."""
    rec = get_extension_eval_record(domain, prompt)
    if rec is not None:
        return rec
    try:
        if is_guard_extension_active():
            deadline = time.monotonic() + _ext_eval_wait_seconds()
            while time.monotonic() < deadline:
                rec = get_extension_eval_record(domain, prompt)
                if rec is not None:
                    return rec
                time.sleep(0.04)
        else:
            time.sleep(0.015)
            return get_extension_eval_record(domain, prompt)
    except Exception:
        return get_extension_eval_record(domain, prompt)
    return get_extension_eval_record(domain, prompt)


def _evaluate_prompt_coalesced_raw(
    platform: str, domain: str, prompt: str, client_ip: str, url: str, method: str,
) -> tuple[bool, str, str, str, str]:
    """One evaluate per domain+prompt; parallel ChatGPT retries reuse the same decision."""
    # Desktop app traffic: Apps Monitor OFF → no DLP / no Prompt Log.
    # Browser tabs: Browser Monitor Target only (Apps ON alone must not run rules).
    try:
        from extract_office_backend import classify_client_monitor

        mon = classify_client_monitor(domain)
        if mon == "app":
            if not is_apps_monitor_enabled(domain):
                return True, "", "Allowed", prompt, ""
        elif not is_monitored_ai_site(domain)[0]:
            return True, "", "Allowed", prompt, ""
    except Exception:
        pass

    ollama_on = is_ollama_inspection_enabled(domain)
    # Always compute local rules (needed for Redact/Warn even when extension already Allowed).
    local = decide_prompt_locally(prompt)
    # 1. Instant BLOCK when Ollama is off — no LLM wait.
    if not ollama_on:
        if not local[0] or (local[2] or "").lower() == "blocked":
            _log_proxy_block_once(platform, domain, prompt, client_ip, url, method)
            remember_guard_decision(domain, prompt, local)
            return local

    # 2. Extension already evaluated (same eval_id / preview) → reuse, no 2nd Prompt Log.
    # Browser Target Domains: MitM owns wire predict. Peek briefly for extension eval
    # so we do not double-log — never park a chat Send for seconds on sticky Connected.
    # Desktop app traffic: no extension wait (proxy-owned Prompt predict).
    eval_rec = get_extension_eval_record(domain, prompt)
    if eval_rec is None:
        try:
            from extract_office_backend import classify_client_monitor
            _desktop = classify_client_monitor(domain) == "app"
        except Exception:
            _desktop = False
        if not _desktop:
            try:
                # Brief yield only. Long GATEWAY_EXT_EVAL_WAIT (old default 1.8s) + a
                # second wait inside evaluate_prompt caused intermittent Target predict
                # misses / browser timeouts when the extension was sticky Connected.
                eval_rec = _poll_extension_eval(domain, prompt)
            except Exception:
                pass
            if eval_rec is None:
                eval_rec = get_extension_eval_record(domain, prompt)
    if eval_rec is not None:
        ev_act = str(eval_rec.get("action") or "").strip().lower()
        b_rule = str(eval_rec.get("rule") or "Client Security Rule")
        b_msg = str(eval_rec.get("message") or _security_reply_text(b_rule, ""))
        if eval_rec.get("is_blocked") or ev_act in ("blocked", "block"):
            # Extension/desktop already logged Block — enforce only, never 2nd Prompt Log.
            if _blocked_eval_is_masked_send(prompt, eval_rec, local):
                dec = (True, b_rule, "Redacted", prompt, "")
                remember_guard_decision(domain, prompt, dec)
                return dec
            dec = (False, b_rule, "Blocked", prompt, b_msg)
            remember_guard_decision(domain, prompt, dec)
            return dec
        # Ollama ON: never trust a client-side Allowed/Redact/Warn — backend Ollama is authority.
        # (Extension used to time out at 35s and fail-open Allowed, skipping Ollama entirely.)
        if not ollama_on:
            if local[2] in ("Redacted", "Warned"):
                remember_guard_decision(domain, prompt, local)
                return local
            if ev_act in ("redacted", "redact"):
                # Desktop already decided Redact — do not re-log; enforce redaction locally.
                forward = _redacted_forward(prompt, b_msg)
                dec = (True, b_rule, "Redacted", forward, "")
                remember_guard_decision(domain, prompt, dec)
                return dec
            if ev_act in ("warned", "warn", "alert"):
                dec = (True, b_rule, "Warned", prompt, "")
                remember_guard_decision(domain, prompt, dec)
                return dec
            return True, "", "Allowed", prompt, ""

    cached = get_remembered_guard_decision(domain, prompt)
    if cached is not None:
        # Ollama ON: ignore a remembered Allowed from a prior timeout/fail-open — re-check.
        if ollama_on and cached[0] and str(cached[2] or "").lower() == "allowed":
            pass
        else:
            # Same-text retry reuses the verdict. A later identical Send still gets its own Prompt Log row.
            # Carry the remembered action so ChatGPT/retries do not re-log as Allowed.
            try:
                log_repeat_prompt_if_new_send(
                    platform, domain, prompt, client_ip, url, method, decision=cached,
                )
            except Exception:
                pass
            return cached

    key = _prompt_decision_key(domain, prompt)
    with _dedupe_lock:
        wait_ev = _eval_inflight.get(key)
        if wait_ev is None:
            ev = threading.Event()
            _eval_inflight[key] = ev
    if wait_ev is not None:
        # Bound parallel coalesce to eval budget — never park a chat Send for ~100s.
        # Ollama authority needs a longer wait (cold remote load) or waiters fail-open early.
        try:
            _coalesce_cap = float(os.getenv("GATEWAY_EVAL_TIMEOUT", "6") or "6")
        except Exception:
            _coalesce_cap = 6.0
        if ollama_on:
            try:
                _coalesce_cap = max(_coalesce_cap, float(os.getenv("GATEWAY_OLLAMA_EVAL_TIMEOUT", "600") or "600"))
            except Exception:
                _coalesce_cap = 600.0
            # Large-file multi-chunk Ollama needs the full budget (was hard-capped at 125s).
            _wait_s = max(45.0, min(_coalesce_cap + 5.0, 620.0))
        else:
            _wait_s = max(3.0, min(_coalesce_cap + 2.0, 20.0))
        wait_ev.wait(timeout=_wait_s)
        # Leader may publish just after wait returns — re-poll with a TTL covering the wait.
        _mem_ttl = max(float(REPEAT_SEND_GAP), float(_wait_s) + 2.0)
        for _ in range(12):
            cached = get_remembered_guard_decision(domain, prompt, ttl=_mem_ttl)
            if cached is not None:
                return cached
            if wait_ev.is_set():
                cached = get_remembered_guard_decision(domain, prompt, ttl=_mem_ttl)
                if cached is not None:
                    return cached
                break
            time.sleep(0.05)
        # Leader still unpublished — enforce local regex. Never remember a soft Allow that
        # can race ahead of the leader's later Block (same domain|prompt).
        local = decide_prompt_locally(prompt)
        _act = str(local[2] or "").lower()
        if (not local[0]) or _act in ("blocked", "block", "redacted", "warned", "warn", "alert"):
            remember_guard_decision(domain, prompt, local)
        return local

    try:
        decision = evaluate_prompt(platform, domain, prompt, client_ip, url, method)
        remember_guard_decision(domain, prompt, decision)
        return decision
    finally:
        with _dedupe_lock:
            _eval_inflight.pop(key, None)
        ev.set()


def _log_proxy_block_once(platform: str, domain: str, prompt: str, client_ip: str, url: str, method: str) -> None:
    """A prompt the PROXY blocked never reached the AI -> it must still get ONE Blocked row.

    (The extension did not stop it, so nobody else logged it.) Browsers retry the same
    send 2-3 times; one row per prompt per 20 s.
    """
    p = (prompt or "").strip()
    # Full-body / unfurl dumps that start with SharePoint drive-item ids must never become
    # Prompt Log "User Prompt" rows (SP0_… Blocked noise next to the real file row).
    try:
        head = (p.split("\n", 1)[0] or "").strip()
        if _is_sharepoint_item_id(p) or _is_sharepoint_item_id(head) or head.startswith("SP0_") or head.startswith("SP1_"):
            return
        if _is_opaque_wire_blob(p) or _is_opaque_wire_blob(head):
            return
    except Exception:
        if p.startswith("SP0_") or p.startswith("SP1_"):
            return
    try:
        if is_duplicate_event(domain, "proxy-block-log|" + p[:500], ttl=1.2):
            return
    except Exception:
        pass
    # Guard (Enter/Send gate) or the extension already wrote the Blocked row → no 2nd row.
    try:
        if get_extension_eval_record(domain, prompt) is not None:
            return
    except Exception:
        pass

    def _run() -> None:
        try:
            send_to_backend(platform, domain, prompt, client_ip, url, method)
        except Exception:
            pass

    _wrap = globals().get("wrap_client_ctx")
    threading.Thread(target=_wrap(_run) if _wrap else _run, daemon=True).start()


def evaluate_prompt(platform: str, domain: str, prompt: str, client_ip: str, url: str, method: str) -> tuple[bool, str, str, str, str]:
    """Prompt DLP decision.

    Ollama OFF: local regex Guard Rules (Block / Redact / Warn).
    Ollama ON: the backend also looks for the same rules by name and description; action,
    message and log are those of the rule. Ollama down: the regex decision stands.
    """
    ollama_on = is_ollama_inspection_enabled(domain)
    # Local regex always computed (logging / Ollama-off enforcement).
    local = decide_prompt_locally(prompt)
    if not ollama_on:
        if not local[0] or (local[2] or "").lower() == "blocked":
            _log_proxy_block_once(platform, domain, prompt, client_ip, url, method)
            return local

    # 2. Extension / desktop eval — peek only. Coalesced path already waited once;
    # a second multi-second wait here double-parked Target Domain Sends (~3.6s).
    eval_rec = get_extension_eval_record(domain, prompt)
    if eval_rec is not None:
        ev_act = str(eval_rec.get("action") or "").strip().lower()
        b_rule = str(eval_rec.get("rule") or "Client Security Rule")
        b_msg = str(eval_rec.get("message") or _security_reply_text(b_rule, ""))
        if eval_rec.get("is_blocked") or ev_act in ("blocked", "block"):
            # Extension/desktop already logged — enforce Block without a second Prompt Log row.
            if _blocked_eval_is_masked_send(prompt, eval_rec, local):
                return True, b_rule, "Redacted", prompt, ""
            return False, b_rule, "Blocked", prompt, b_msg
        if not ollama_on:
            if local[2] in ("Redacted", "Warned"):
                return local
            if ev_act in ("redacted", "redact"):
                return True, b_rule, "Redacted", _redacted_forward(prompt, b_msg), ""
            if ev_act in ("warned", "warn", "alert"):
                return True, b_rule, "Warned", prompt, ""
            return True, "", "Allowed", prompt, ""
        # Ollama ON: fall through to backend authority (ignore client Allowed).

    p_strip = (prompt or "").strip()
    p_low = p_strip.lower()
    # SharePoint / Copilot drive-item ids are never typed prompts (and must not Block-log).
    if _is_sharepoint_item_id(p_strip) or _is_opaque_wire_blob(p_strip):
        return True, "", "Allowed", prompt, ""
    if (
        not p_strip
        or "/contrib_service" in p_low
        or "contrib_service" in p_low
        or "/contrib/" in p_low
        or p_low in ("@ upload_attachment", "@upload_attachment", "upload_attachment")
        or p_low.startswith(("@ upload_attachment", "@upload_attachment", "upload_attachment"))
        or re.fullmatch(r"(?:gemini|gpt|claude|llama|mistral|deepseek|qwen|grok)[-\d\.]+[a-z0-9\-]*", p_low)
        or p_low.startswith(("gemini-1.", "gemini-2.", "gemini-pro", "gemini-flash"))
        or any(m in p_low for m in ("openxmlformats", "wordprocessingml", "spreadsheetml", "presentationml", "2fvnd."))
        or "ic3product" in p_low
        or "copilotconsumer" in p_low
        or "getuserproperties" in p_low
        or "getmigrationstatus" in p_low
        or "getispicassouser" in p_low
        or p_low.startswith('{"action"')
        or (p_low.startswith("{") and any(k in p_low for k in ('"action":', '"action" :', '"target":', '"ic3product"', '"useglobalendpoint"')))
    ):
        return True, "", "Allowed", prompt, ""

    get_guard_rules()
    local = decide_prompt_locally(prompt)
    local_allowed, local_rt, local_action, local_fwd, local_reply = local

    # Instant path — do not wait on AI Guard Bot (up to ~95s) when regex already blocked and Ollama is off.
    if not ollama_on and ((not local_allowed) or (local_action or "").lower() == "blocked"):
        def _log_local_block() -> None:
            try:
                payload = json.dumps({
                    "platform": platform,
                    "prompt": prompt,
                    "client_ip": client_ip,
                    **_agent_wire_fields(),
                    "metadata": {
                        "domain": domain,
                        "url": url,
                        "method": method,
                        "is_blocked": True,
                        "blocked_reason": local_rt or "Guard Rule",
                        **_agent_metadata_fields(),
                    },
                }).encode("utf-8")
                req = urllib.request.Request(
                    f"{GATEWAY_BACKEND_URL}/api/browser-ai/intercept",
                    data=payload,
                    headers=_backend_headers({"Content-Type": "application/json"}),
                    method="POST",
                )
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(req, timeout=20) as resp:
                    if resp.status == 200:
                        print(f"[Gateway Proxy] Local block successfully logged to backend: {platform} | Rule: {local_rt}", flush=True)
            except Exception as e:
                print(f"[Gateway Proxy WARNING] Failed to log local block to backend: {e}", flush=True)

        _wrap = globals().get("wrap_client_ctx")
        threading.Thread(target=_wrap(_log_local_block) if _wrap else _log_local_block, daemon=True).start()
        return False, local_rt, local_action or "Blocked", local_fwd, local_reply

    # Sync backend only when Layer-2 is actually needed (Ollama / legacy AI bot).
    # Do NOT wait on /intercept just because a rules fetch once failed — local regex
    # + async Prompt Log already cover enforcement (was making every Send feel slow).
    # Prompt Optimization: the backend returns the shortened text the site should receive.
    optimize_on = is_prompt_optimization_enabled(domain)
    need_backend = has_ai_bot_rules() or ollama_on or optimize_on

    if need_backend:
        allowed, rt, action, forward, reply, eval_err = send_to_backend(platform, domain, prompt, client_ip, url, method)
        if eval_err and not ollama_on:
            print(f"[Gateway Proxy] AI Guard Bot prompt eval failed | {eval_err}")
            # Bot hang/timeout must not erase local regex — re-check before fail-open.
            local2 = decide_prompt_locally(prompt)
            if (not local2[0]) or (local2[2] or "").lower() == "blocked" or local2[2] in ("Redacted", "Warned"):
                return local2
        if ollama_on:
            # The backend checked the same Guard Rules twice: by meaning (Ollama) and by pattern.
            # It is unreachable or Ollama gave no answer: the pattern decision stands.
            act = str(action or "").strip().lower()
            if eval_err:
                return local
            if allowed and act in ("", "allowed"):
                # Ollama's verdict is final: a pattern match it cleared is sent (the backend logged it).
                return True, "", "Allowed", _optimized(forward, prompt), ""
            if not allowed:
                return False, rt, action or "Blocked", forward or prompt, reply
            if act in ("redacted", "redact"):
                again = decide_prompt_locally(forward or prompt)
                return True, rt, "Redacted", again[3] if again[2] == "Redacted" else (forward or prompt), ""
            warning = local_reply if local_rt == rt else _warning_for_rule_name(rt)
            return True, rt, "Warned", _optimized(forward, prompt), warning
        if optimize_on and not has_ai_bot_rules():
            # Ollama inspection off: the regex rules decided; only the shortened text is taken.
            if eval_err or local_action == "Redacted" and not forward:
                return local
            if local_action == "Redacted":
                again = decide_prompt_locally(forward)
                return True, local_rt, "Redacted", again[3] if again[2] == "Redacted" else forward, local_reply
            if local_action == "Warned":
                return True, local_rt, "Warned", _optimized(forward, prompt), local_reply
            return True, "", "Allowed", _optimized(forward, prompt), ""
        merged = _merge_guard_decisions(local, (allowed, rt, action, forward, reply))
        return merged

    if local_action in ("Redacted", "Warned"):
        log_prompt_async(platform, domain, prompt, client_ip, url, method)
        return local_allowed, local_rt, local_action, local_fwd, local_reply

    log_prompt_async(platform, domain, prompt, client_ip, url, method)
    return True, "", "Allowed", prompt, ""


def _optimized(forward: str, prompt: str) -> str:
    """The shortened prompt from the backend, or the prompt as written (never a warning notice)."""
    f = (forward or "").strip()
    p = (prompt or "").strip()
    if not f or f == p or "[GATEWAY WARNING]" in f or "[GATEWAY REDACTED]" in f:
        return prompt
    # Must actually be shorter — never replace with a longer/equal rewrite by mistake.
    if len(f) >= len(p):
        return prompt
    return f


def _fail_open() -> bool:
    return _env("GATEWAY_FAIL_OPEN") in ("1", "true", "TRUE", "yes", "YES")


def get_control_settings(force_network: bool = False) -> dict:
    """Fetch browser interaction controls. Request path = memory; bg poller force_network."""
    global _cached_controls, _controls_fetched_at, _controls_from_backend
    global _controls_refresh_inflight, _controls_tried_at
    _ensure_background_config_refresh()
    if not force_network and _controls_fetched_at > 0:
        return _cached_controls
    if not GATEWAY_BACKEND_URL:
        return _cached_controls

    with _controls_refresh_lock:
        if _controls_refresh_inflight:
            return _cached_controls
        if not force_network and _controls_fetched_at > 0:
            return _cached_controls
        # Server down since start: every upload and Send asked it again and waited. The
        # background poller keeps trying; requests ask at most once per few seconds.
        if not force_network and time.time() - _controls_tried_at < 5.0:
            return _cached_controls
        _controls_tried_at = time.time()
        _controls_refresh_inflight = True
    try:
        return _get_control_settings_unlocked()
    finally:
        with _controls_refresh_lock:
            _controls_refresh_inflight = False


def _get_control_settings_unlocked() -> dict:
    global _cached_controls, _controls_fetched_at, _controls_from_backend
    data = _fetch_json(f"{GATEWAY_BACKEND_URL}/api/browser-ai/controls?{_agent_governance_qs()}")
    if data is None:
        data = _fetch_json(f"{GATEWAY_BACKEND_URL}/api/browser-ai/controls")
    if data and isinstance(data.get("controls"), dict):
        c = data["controls"]
        with _cache_lock:
            _cached_controls = _controls_dict_from_payload(c, default_enabled=False)
            _controls_from_backend = True
            _controls_fetched_at = time.time()
        print(
            "[Gateway Proxy] Controls refreshed | "
            f"enabled={_cached_controls['enabled']} "
            f"upload={_cached_controls['block_upload']} "
            f"download={_cached_controls.get('block_download', False)} "
            f"clipboard={_cached_controls.get('block_clipboard', False)} "
            f"drag={_cached_controls.get('block_drag_drop', False)} "
            f"screenshot={_cached_controls.get('block_screenshot', False)} "
            f"corporate={_cached_controls.get('enforce_corporate_domains', False)} "
            f"ollama={_cached_controls.get('enable_ollama_inspection', False)} "
            f"prompt_opt={_cached_controls.get('enable_prompt_optimization', False)}"
        )
    # Controls fetch failed — fallback to offline governance caches
    if not _controls_from_backend:
        from guard_platform import data_dir
        for gf in ("governance_cache.json", "chrome_storage_cache.json"):
            fp = os.path.join(data_dir(), gf)
            if os.path.isfile(fp):
                try:
                    with open(fp, "r", encoding="utf-8") as f:
                        c_gov = json.load(f)
                    with _cache_lock:
                        # Disk cache from agent usually omits master "enabled"; treat as on.
                        merged = dict(c_gov)
                        if "enabled" not in merged:
                            merged["enabled"] = True
                        _cached_controls = _controls_dict_from_payload(merged, default_enabled=True)
                        _controls_from_backend = True
                    break
                except Exception:
                    pass
    return _cached_controls


def is_ollama_inspection_enabled(domain: str = "") -> bool:
    """Return True if Ollama inspection is active and covers this domain."""
    c = get_control_settings()
    if not c.get("enable_ollama_inspection"):
        return False
    targets = (c.get("ollama_inspection_target_websites") or "").strip().lower()
    if not targets or targets in ("all", "*"):
        return True
    if not domain:
        return True
    d = domain.strip().lower()
    for t in targets.split(","):
        clean = t.strip().lower()
        if clean and (d == clean or d.endswith("." + clean) or clean in d):
            return True
    return False


def is_prompt_optimization_enabled(domain: str = "") -> bool:
    """Browser Settings → Prompt Optimization: its own switch (the backend shortens long prompts)."""
    return bool(get_control_settings().get("enable_prompt_optimization"))


def prompt_exceeds_one_line(prompt: str) -> bool:
    """True when the prompt has at least two non-empty lines (matches Go promptExceedsOneLine)."""
    n = 0
    for line in (prompt or "").strip().split("\n"):
        if line.strip():
            n += 1
            if n >= 2:
                return True
    return False


def controls_active(key: str) -> bool:
    """True when master enable is on and the named control is enabled.

    If controls were never loaded from the backend, do NOT invent policies
    (especially block_upload) — fail open until admin settings are fetched.
    """
    c = get_control_settings()
    if not _controls_from_backend:
        return False
    return bool(c.get("enabled")) and bool(c.get(key))


# ── Browser Settings: Download block enforced by the EXE proxy ──────────────
# Works with or without the browser extension (same idea as Site Block).

_DOWNLOAD_MIME_MARKERS = (
    "application/octet-stream", "application/pdf", "application/zip", "application/x-zip",
    "application/x-7z", "application/x-rar", "application/gzip", "application/x-tar",
    "application/vnd.openxmlformats", "application/vnd.ms-", "application/msword",
    "application/vnd.oasis.opendocument", "text/csv", "application/csv",
    "application/x-msdownload", "application/x-msi", "application/rtf",
)


def _host_in_site_list(host: str, raw: str) -> bool:
    """host matches a comma/space list of domains (subdomains included)."""
    h = (host or "").strip().lower().lstrip(".")
    if not h:
        return False
    for part in re.split(r"[;,\s]+", raw or ""):
        d = _normalize_domain(part) if part.strip() else ""
        if d and (h == d or h.endswith("." + d)):
            return True
    return False


def _control_site_applies(host: str, target_key: str) -> bool:
    """Per-control target list (ALL / * → admin Target Websites; empty / none → off).

    Same rule as the extension and dashboard: each control uses only its own list.
    """
    c = get_control_settings()
    raw = (c.get(target_key) or "").strip()
    if not raw or raw.lower() == "none":
        return False
    if raw.upper() in ("ALL", "*"):
        try:
            return bool(detect_target(host)[0])
        except Exception:
            return False
    return _host_in_site_list(host, raw)


def _download_site_applies(host: str) -> bool:
    return _control_site_applies(host, "download_target_websites")


def _upload_site_applies(host: str) -> bool:
    return _control_site_applies(host, "upload_target_websites")


def _file_extension_site_applies(host: str) -> bool:
    return _control_site_applies(host, "file_extension_target_websites")


def _clipboard_site_applies(host: str) -> bool:
    return _control_site_applies(host, "clipboard_target_websites")


def _drag_drop_site_applies(host: str) -> bool:
    return _control_site_applies(host, "drag_drop_target_websites")


def _screenshot_site_applies(host: str) -> bool:
    return _control_site_applies(host, "screenshot_target_websites")


def extension_connected_in_this_browser() -> bool:
    """The browser of the current request has a live extension (one in Edge does not cover Chrome)."""
    try:
        if not is_guard_extension_active():
            return False
        from guard_platform import data_dir

        with open(os.path.join(data_dir(), "extension_instances.json"), "r", encoding="utf-8") as f:
            rows = [r for r in json.load(f).values() if isinstance(r, dict)]
    except FileNotFoundError:
        return True  # older extension builds: only the laptop-wide status exists
    except Exception:
        return False
    connected = {str(r.get("browser") or "").lower() for r in rows if str(r.get("status") or "").lower() == "connected"}
    keys = _client_browser_keys()
    return not rows or "" in connected or (bool(connected) and not keys) or bool(keys & connected)


def browser_page_controls_for_host(host: str) -> dict:
    """Active clipboard/drag-drop/screenshot flags for MitM page inject (Guard-only).

    Extension On → empty (extension owns in-page UX). Extension Off → MitM injects.
    """
    out = {
        "block_clipboard": False,
        "clipboard_block_message": "",
        "block_drag_drop": False,
        "drag_drop_block_message": "",
        "block_screenshot": False,
        "screenshot_block_message": "",
    }
    if extension_connected_in_this_browser():
        return out
    if not _controls_from_backend:
        get_control_settings()
    if not _controls_from_backend:
        return out
    c = get_control_settings()
    if not c.get("enabled"):
        return out
    h = (host or "").strip().lower()
    if controls_active("block_clipboard") and _clipboard_site_applies(h):
        out["block_clipboard"] = True
        out["clipboard_block_message"] = (
            (c.get("clipboard_block_message") or c.get("governance_block_message") or "").strip()
            or "Clipboard copy/paste is restricted by corporate security policy."
        )
    if controls_active("block_drag_drop") and _drag_drop_site_applies(h):
        out["block_drag_drop"] = True
        out["drag_drop_block_message"] = (
            (c.get("drag_drop_block_message") or c.get("governance_block_message") or "").strip()
            or "Drag and drop into this AI tool is restricted by corporate security policy."
        )
    if controls_active("block_screenshot") and _screenshot_site_applies(h):
        out["block_screenshot"] = True
        out["screenshot_block_message"] = (
            (c.get("screenshot_block_message") or c.get("governance_block_message") or "").strip()
            or "Screen capture is restricted on this AI workspace by corporate security policy."
        )
    return out


def browser_page_controls_needed(host: str) -> bool:
    """True when Guard-only MitM should inject clipboard/drag/screenshot page helpers."""
    cfg = browser_page_controls_for_host(host)
    return bool(cfg.get("block_clipboard") or cfg.get("block_drag_drop") or cfg.get("block_screenshot"))


def file_extension_violates(host: str, file_name: str) -> tuple[bool, str]:
    """True when Browser Settings file-type policy blocks this filename on host."""
    if not controls_active("block_file_extension"):
        return False, ""
    if not _file_extension_site_applies(host):
        return False, ""
    c = get_control_settings()
    mode = (c.get("file_extension_mode") or "block_listed").strip().lower()
    name = (file_name or "").strip()
    ext = ""
    if "." in name:
        ext = name.rsplit(".", 1)[-1].strip().lower()
    if not ext:
        return False, ""
    if mode == "allow_listed":
        allowed = [
            x.strip().lstrip(".").lower()
            for x in re.split(r"[,;\s]+", c.get("allowed_file_extensions") or "")
            if x.strip()
        ]
        if allowed and ext not in allowed:
            msg = (c.get("file_extension_block_message") or "").strip() or (
                f"File '{name}' is not permitted. Only approved file types may be uploaded."
            )
            return True, msg
        return False, ""
    restricted = [
        x.strip().lstrip(".").lower()
        for x in re.split(r"[,;\s]+", c.get("restricted_file_extensions") or "")
        if x.strip()
    ]
    if restricted and ext in restricted:
        msg = (c.get("file_extension_block_message") or "").strip() or (
            f"File '{name}' (.{ext}) is restricted by corporate DLP policy."
        )
        return True, msg
    return False, ""


def download_block_host(flow: http.HTTPFlow) -> str:
    """Target site this download belongs to ('' = not blocked).

    Files are often served from a CDN (files.oaiusercontent.com, googleusercontent…),
    so the page that started it (Referer / Origin) counts too.
    """
    if not controls_active("block_download"):
        return ""
    hosts = [flow.request.pretty_host or ""]
    for hdr in ("referer", "origin"):
        v = flow.request.headers.get(hdr) or ""
        if v:
            try:
                hosts.append(urllib.parse.urlparse(v).hostname or "")
            except Exception:
                pass
    for h in hosts:
        if h and _download_site_applies(h):
            return h.lower()
    return ""


def response_is_file_download(flow: http.HTTPFlow) -> tuple[bool, str]:
    """(is_download, filename) from response headers only — no body read."""
    resp = flow.response
    if resp is None:
        return False, ""
    cd = resp.headers.get("content-disposition") or ""
    fname = ""
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", cd, re.I)
    if m:
        fname = urllib.parse.unquote(m.group(1)).strip()
    if "attachment" in cd.lower():
        return True, fname or "file"
    req_dest = (flow.request.headers.get("sec-fetch-dest") or "").lower()
    ct = (resp.headers.get("content-type") or "").lower()
    # Top-level navigation to a file (link click / window.open) = browser download.
    if req_dest in ("document", "iframe") and any(m_ in ct for m_ in _DOWNLOAD_MIME_MARKERS):
        name = fname or (flow.request.path or "").split("?", 1)[0].rsplit("/", 1)[-1] or "file"
        return True, name
    return False, ""


def make_download_blocked_response(flow: http.HTTPFlow, site: str, fname: str) -> None:
    c = get_control_settings()
    msg = (c.get("download_block_message") or c.get("governance_block_message") or "").strip() or (
        "Downloading files from this website is restricted by corporate security policy."
    )
    safe_msg = html.escape(msg)
    safe_name = html.escape(fname or "file")
    body = (
        "<!doctype html><html><head><meta charset='utf-8'><title>Download Restricted</title></head>"
        "<body style='font-family:Segoe UI,Arial,sans-serif;background:#fff7f7;color:#7f1d1d;"
        "display:flex;align-items:center;justify-content:center;height:100vh;margin:0'>"
        "<div style='max-width:560px;padding:32px;border:1px solid #fecaca;border-radius:12px;background:#fff'>"
        f"<h2 style='margin-top:0'>Download Restricted</h2><p>{safe_msg}</p>"
        f"<p style='color:#991b1b'>File: <b>{safe_name}</b></p>"
        "<p style='color:#6b7280;font-size:13px'>YP-Raksha Guard</p></div></body></html>"
    ).encode("utf-8")
    flow.response = http.Response.make(
        403, body, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
                    "X-YP-Raksha": "download-blocked"},
    )
    try:
        payload = json.dumps({
            "platform": canonical_target_domain(site) if "canonical_target_domain" in globals() else site,
            "prompt": f"--download [DOWNLOAD RESTRICTED] {fname or 'file'}",
            "client_ip": get_client_ip(flow) if "get_client_ip" in globals() else "",
            **_agent_wire_fields(),
            "metadata": {
                "domain": site, "url": flow.request.url, "method": flow.request.method,
                "is_blocked": True, "blocked_reason": "Download Restricted",
                "predicted_category": "DOWNLOAD_GOVERNANCE", **_agent_metadata_fields(),
            },
        }).encode("utf-8")

        def _post():
            try:
                req = urllib.request.Request(
                    f"{str(GATEWAY_BACKEND_URL).rstrip('/')}/api/browser-ai/intercept",
                    data=payload, headers=_backend_headers({"Content-Type": "application/json"}), method="POST",
                )
                urllib.request.urlopen(req, timeout=4)
            except Exception:
                pass

        threading.Thread(target=_post, daemon=True).start()
    except Exception:
        pass
    print(f"[Gateway Proxy] DOWNLOAD BLOCKED | {site} | {fname or 'file'}", flush=True)


# ─────────────────────────────────────────────
# Helper Functions
# ─────────────────────────────────────────────



# Flag-only groups such as (?i), (?s), (?-i), (?im-s) — never scoped (?i:...) groups.
_INLINE_FLAG_GROUP = re.compile(r"(?<!\\)\(\?([a-zA-Z]*-?[a-zA-Z]*)\)")


def _hoist_inline_flags(p: str) -> str:
    """Backend (Go) accepts (?i) anywhere, e.g. 'a|(?i)b'; Python 3.11+ rejects flags after
    position 0 and the rule would be silently skipped. IGNORECASE is always on, so drop the
    flag groups and re-apply m/s/x globally."""
    extra: set[str] = set()

    def _strip(m: re.Match) -> str:
        on = m.group(1).split("-", 1)[0]
        extra.update(ch for ch in on.lower() if ch in "msx")
        return ""

    body = _INLINE_FLAG_GROUP.sub(_strip, p)
    return (f"(?{''.join(sorted(extra))})" if extra else "") + body


from guard_regex import (  # noqa: E402  shared Guard Rule regex engine
    _HAS_RE2, _google_re2, _guard_regex_portable, _guard_anchor_positions,
    _guard_normalize_anchors, compile_guard_regex, rule_hit,
    _GUARD_RISKY_RE, _GUARD_MATCH_BUDGET_S, _GuardTimeout, _GuardedRegex,
)
_compile_guard_regex = compile_guard_regex


_RULE_WINDOW_CHARS = 300_000   # one regex run stays bounded (admin patterns can be slow)
_RULE_WINDOW_OVERLAP = 2_000   # a match across a window edge is whole in the next window


def _rule_hit_whole_text(regex, text: str) -> bool:
    """rule_hit over ALL of `text`, window by window.

    Only the first 300,000 characters used to be checked, so anything further down a large
    file was never compared with the rules. Windows start and end on whitespace: cutting
    inside a number would create hits (and misses) that are not in the file.
    """
    n = len(text)
    if n <= _RULE_WINDOW_CHARS:
        return rule_hit(regex, text)

    def _space_before(pos: int, floor: int) -> int:
        for i in range(pos, max(floor, pos - _RULE_WINDOW_OVERLAP), -1):
            if text[i].isspace():
                return i
        return pos

    start = 0
    while start < n:
        end = start + _RULE_WINDOW_CHARS
        if end >= n:
            return rule_hit(regex, text[start:])
        end = _space_before(end, start)
        if rule_hit(regex, text[start:end]):
            return True
        start = _space_before(end - _RULE_WINDOW_OVERLAP, start)
    return False


def rule_matches_prompt(rule: dict, prompt: str) -> bool:
    """True only when the admin-configured regex has a real (non-empty, non-exempt) match.
    Same semantics as agent/guard_regex.rule_hit, also on the " -- caption" split part."""
    regex = rule.get("regex")
    if regex is None or not prompt:
        return False
    eval_text = prompt
    if _rule_hit_whole_text(regex, eval_text):
        return True
    # If prompt has "<filename> -- <caption/prompt>", also check caption part individually
    if " -- " in eval_text:
        parts = eval_text.split(" -- ", 1)
        if len(parts) > 1 and parts[1].strip():
            return _rule_hit_whole_text(regex, parts[1].strip())
    return False


def mask_sensitive_value(val: str) -> str:
    """Masks sensitive text partially instead of replacing with [REDACTED].
    Example: Aadhaar (12 digits) '4573 4747 4637' -> '4573 47XX XXXX'
    """
    if not val:
        return val
    if "@" in val and re.match(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$", val):
        parts = val.split("@", 1)
        user, domain = parts[0], parts[1]
        masked_user = user[0] + "*" * (len(user) - 1) if len(user) <= 2 else user[0] + "*" * (len(user) - 2) + user[-1]
        return masked_user + "@" + domain

    if re.match(r"^[A-Za-z]{5}[0-9]{4}[A-Za-z]$", val):
        return val[:5] + "XXXX" + val[9:]

    digits = [ch for ch in val if ch.isdigit()]
    d_count = len(digits)
    if d_count >= 4:
        if d_count == 12:
            visible_from_start, visible_from_end = 6, 0
        elif 13 <= d_count <= 19:
            visible_from_start, visible_from_end = 6, 4
        elif d_count == 10:
            visible_from_start, visible_from_end = 5, 0
        elif d_count == 9:
            visible_from_start, visible_from_end = 3, 0
        else:
            visible_from_start, visible_from_end = (d_count + 1) // 2, 0

        res, d_idx = [], 0
        for ch in val:
            if ch.isdigit():
                if d_idx < visible_from_start or d_idx >= (d_count - visible_from_end):
                    res.append(ch)
                else:
                    res.append("X")
                d_idx += 1
            else:
                res.append(ch)
        return "".join(res)

    if d_count > 0 and len([ch for ch in val if ch.isalpha()]) == 0:
        return re.sub(r"\d", "X", val)

    res, first_seen = [], False
    for ch in val:
        if ch.isalnum():
            if not first_seen:
                res.append(ch)
                first_seen = True
            else:
                res.append("X")
        else:
            res.append(ch)
    return "".join(res)


def _redacted_forward(prompt: str, warning_message: str = "", rule: dict | None = None) -> str:
    """Mask matching words. The rule reason stays in the log, not in the site request."""
    text = prompt or ""
    if rule and rule.get("regex") and text:
        try:
            text = rule["regex"].sub(lambda m: mask_sensitive_value(m.group(0)), text)
        except Exception:
            pass
    return text


def _redact_notice_for_rule(rule_name: str) -> str:
    """Build chat redaction notice from admin rule config only."""
    w = _warning_for_rule_name(rule_name)
    return _redacted_forward("", w).strip()


def _action_rank(action: str) -> int:
    a = (action or "").upper()
    if a in ("BLOCKED", "BLOCK"):
        return 3
    if a in ("REDACTED", "REDACT"):
        return 2
    if a in ("WARNED", "WARN", "ALERT"):
        return 1
    return 0


def _file_scan_guard_metadata(
    scanned: str,
    upload_images: list[str],
    rule_hit: bool,
    rule_name: str,
    rule_action: str,
    *,
    scan_evaluated: bool = False,
    scan_eval_error: str = "",
) -> dict:
    """Proxy scan decision for backend log — avoids duplicate guard evaluation."""
    has_content = bool((scanned or "").strip() or upload_images)
    if not has_content:
        return {}
    # Extract/scan failed — never stamp Allowed (file must not miss Prompt Log as OK).
    if (scan_eval_error or "").strip():
        return {
            "scan_guard_decided": True,
            "scan_guard_action": "Verification Failed",
            "scan_guard_eval_error": (scan_eval_error or "").strip()[:300],
            "is_blocked": True,
        }
    meta: dict = {"scan_guard_decided": True}
    act = (rule_action or "").upper()
    if rule_hit and act == "BLOCK":
        meta["scan_guard_action"] = "Blocked"
    elif rule_hit and act == "REDACT":
        meta["scan_guard_action"] = "Redacted"
    elif rule_hit and act in ("WARN", "ALERT"):
        meta["scan_guard_action"] = "Warned"
    else:
        meta["scan_guard_action"] = "Allowed"
    if rule_hit and (rule_name or "").strip():
        meta["scan_rule_triggered"] = rule_name.strip()
        w = _warning_for_rule_name(rule_name)
        if w:
            meta["scan_warning_message"] = w
    return meta


def _merge_file_scan_backend(
    rule_hit: bool,
    rule_name: str,
    rule_action: str,
    allowed: bool,
    rt_name: str,
    action: str,
) -> tuple[bool, str, str]:
    """Merge backend file-scan result (regex + bot) into local rule decision."""
    rt = (rt_name or "").strip()
    if not rt:
        return rule_hit, rule_name, rule_action
    act = (action or "").upper()
    if (not allowed or act in ("BLOCKED", "BLOCK")) and act not in ("REDACTED", "REDACT", "WARNED", "WARN"):
        if _action_rank("BLOCK") >= _action_rank(rule_action):
            return True, rt, "BLOCK"
    elif act in ("REDACTED", "REDACT"):
        if _action_rank("REDACT") >= _action_rank(rule_action):
            return True, rt, "REDACT"
    elif act in ("WARNED", "WARN", "ALERT"):
        if _action_rank("WARN") >= _action_rank(rule_action):
            return True, rt, "WARN"
    elif not allowed:
        if _action_rank("BLOCK") >= _action_rank(rule_action):
            return True, rt, "BLOCK"
    return rule_hit, rule_name, rule_action


def _merge_guard_decisions(
    local: tuple[bool, str, str, str, str],
    backend: tuple[bool, str, str, str, str] | None,
) -> tuple[bool, str, str, str, str]:
    """Merge regex (local) + AI bot (backend). BLOCK beats REDACT beats ALLOW."""
    allowed_l, rule_l, action_l, forward_l, reply_l = local
    if backend is None:
        return local
    allowed_b, rule_b, action_b, forward_b, reply_b = backend
    rank_l = _action_rank(action_l)
    rank_b = _action_rank(action_b)
    if not allowed_l:
        rank_l = max(rank_l, 3)
    if not allowed_b:
        rank_b = max(rank_b, 3)
    if rank_l >= rank_b:
        pick = (allowed_l, rule_l, action_l, forward_l, reply_l)
    else:
        pick = (allowed_b, rule_b, action_b, forward_b, reply_b)
    allowed, rule, action, forward, reply = pick
    if _action_rank(action) >= 3:
        allowed = False
        action = "Blocked"
    elif _action_rank(action) == 2 and action not in ("Redacted",):
        action = "Redacted"
    elif _action_rank(action) == 1 and action not in ("Warned",):
        action = "Warned"
    return allowed, rule, action, forward, reply


def rule_block_message(rule_name: str) -> str:
    """The admin-written block message of a Guard Rule ('' when the rule has none).

    Block replies must show exactly this text — nothing prepended or appended.
    """
    name = (rule_name or "").strip().lower()
    if not name:
        return ""
    try:
        for r in list(_cached_rules or []):
            if str(r.get("name") or "").strip().lower() == name:
                return str(r.get("warning_message") or "").strip()
    except Exception:
        pass
    return ""


try:  # block popups (agent + proxy) read the admin's message through this lookup
    import guard_platform as _gp_blockmsg

    _gp_blockmsg.set_block_message_resolver(rule_block_message)
except Exception:
    pass


def _security_reply_text(rule_triggered: str, warning_message: str = "") -> str:
    w = (warning_message or "").strip()
    if w:
        return w
    name = (rule_triggered or "").strip()
    if name:
        return f"Blocked by YP-Raksha ({name})."
    return "Blocked by YP-Raksha."


def _wait_rules_ready(timeout_s: float = 1.5) -> None:
    """Cold start: do not Allow on empty cache while first /rules pull is still in flight."""
    if _rules_fetched_at > 0 or _cached_rules:
        return
    try:
        threading.Thread(
            target=lambda: get_guard_rules(force_network=True),
            name="gateway-rules-ready-pull",
            daemon=True,
        ).start()
    except Exception:
        pass
    deadline = time.monotonic() + max(0.1, float(timeout_s))
    while time.monotonic() < deadline:
        if _rules_fetched_at > 0 or _cached_rules:
            return
        time.sleep(0.05)


def decide_prompt_locally(prompt: str) -> tuple[bool, str, str, str, str]:
    """Apply admin-added regex rules only; strictest action wins (BLOCK > REDACT > WARN).
    Every matching REDACT rule is masked, not only the first."""
    _wait_rules_ready(1.5)
    rules = [r for r in get_guard_rules() if _normalize_rule_action(r.get("action")) != "ALLOW"]
    rules.sort(key=lambda r: -_action_rank(_normalize_rule_action(r.get("action"))))

    redact_hits: list[dict] = []
    best_warn = None
    for r in rules:
        if not rule_matches_prompt(r, prompt):
            continue
        rule_action = _normalize_rule_action(r.get("action"))
        if rule_action == "BLOCK":
            return False, r["name"], "Blocked", prompt, _security_reply_text(r["name"], r.get("warning_message", ""))
        if rule_action == "REDACT":
            redact_hits.append(r)
        elif rule_action == "WARN" and best_warn is None:
            best_warn = r

    if redact_hits:
        forward = prompt
        for r in redact_hits:
            forward = _redacted_forward(forward, r.get("warning_message", ""), r)
        return True, redact_hits[0]["name"], "Redacted", forward, ""

    if best_warn is not None:
        r = best_warn
        # reply = the admin's warning text, so the Warn toast shows it (text sent to the site is unchanged).
        return (True, r["name"], "Warned", _warning_forward(prompt, r.get("warning_message", "")),
                (r.get("warning_message") or "").strip())

    # No built-in / hardcoded DLP patterns — only admin-added rules above.
    return True, "", "Allowed", prompt, ""


def _warning_forward(prompt: str, warning_message: str = "") -> str:
    """Leave the typed prompt unchanged. The warning stays in the log, not in the site request."""
    return prompt or ""


_PROMPT_APP_WAIT_S = 0.0  # Prompt Log posts immediately; backend merges the same send.
# Prompt Log posts immediately. Backend merges extension + proxy rows of the SAME send.
_PROMPT_EXT_WAIT_S = 0.0


def _client_browser_keys() -> set[str]:
    """Extension browser keys the current request can belong to (empty = unknown browser).

    Brave / Vivaldi / Arc send a plain Chrome UA, so the client process decides when it is known.
    """
    try:
        from extract_office_backend import _client_ua_tls, _process_name_for_local_port, current_client_ua

        ua = current_client_ua().lower()
        if "edg/" in ua:
            return {"edge"}
        if "opr/" in ua or "opera" in ua:
            return {"opera"}
        if "vivaldi" in ua:
            return {"vivaldi"}
        if "firefox/" in ua:
            return {"firefox"}
        if "chrome/" in ua or "chromium/" in ua:
            proc = ""
            if str(getattr(_client_ua_tls, "peer_ip", "") or "") in ("127.0.0.1", "::1", "localhost"):
                proc = _process_name_for_local_port(int(getattr(_client_ua_tls, "port", 0) or 0)).lower()
            if not proc:
                return {"chrome", "brave", "vivaldi"}
            for key in ("brave", "vivaldi"):
                if key in proc:
                    return {key}
            return {"chrome"}
        if "safari/" in ua:
            return {"safari"}
    except Exception:
        pass
    return set()


def _prompt_log_wait_seconds(domain: str) -> float:
    """How long the proxy's Prompt Log row waits for the extension's own row.

    No connected extension in the browser that sent the prompt → 0 (Guard logs at once).
    """
    try:
        from extract_office_backend import classify_client_monitor

        if classify_client_monitor(domain) == "app":
            return _PROMPT_APP_WAIT_S
    except Exception:
        pass
    try:
        from guard_platform import data_dir

        # Read the agent's file, not agent_ext_instances: that module caches per process.
        with open(os.path.join(data_dir(), "extension_instances.json"), "r", encoding="utf-8") as f:
            rows = json.load(f)
        copies = [r for r in rows.values() if isinstance(r, dict)]
    except FileNotFoundError:
        copies = []
    except Exception:
        return _PROMPT_EXT_WAIT_S  # unreadable (mid-write) → keep the duplicate protection
    if not copies:
        # Older extension builds send no install ID → only the laptop-wide status exists.
        return _PROMPT_EXT_WAIT_S if is_guard_extension_active() else 0.0
    connected = {
        str(r.get("browser") or "").strip().lower()
        for r in copies
        if str(r.get("status") or "").strip().lower() == "connected"
    }
    if not connected:
        return 0.0
    keys = _client_browser_keys()
    if not keys or "" in connected or keys & connected:
        return _PROMPT_EXT_WAIT_S
    return 0.0


# ChatGPT/Claude packet retries of ONE Send often land within ~0.5s — collapse those.
# A later identical Send after this gap still gets its own Prompt Log row.
_PROMPT_LOG_RETRY_S = 0.50
_prompt_log_at: dict[str, float] = {}
_prompt_log_at_lock = threading.Lock()
_prompt_send_tls = threading.local()


def begin_prompt_send() -> str:
    """New send id for this user Send. Packet retries reuse the same id on this thread."""
    sid = f"px_{int(time.time() * 1000):x}_{id(threading.current_thread()) & 0xFFFF:x}"
    _prompt_send_tls.send_id = sid
    return sid


def current_prompt_send_id() -> str:
    return str(getattr(_prompt_send_tls, "send_id", "") or "")


def note_prompt_logged(domain: str, prompt: str) -> None:
    key = _prompt_decision_key(domain, prompt)
    with _prompt_log_at_lock:
        _prompt_log_at[key] = time.time()
        if len(_prompt_log_at) > 4000:
            cutoff = time.time() - 30.0
            dead = [k for k, ts in _prompt_log_at.items() if ts < cutoff]
            for k in dead[:2000]:
                _prompt_log_at.pop(k, None)


def log_repeat_prompt_if_new_send(
    platform: str,
    domain: str,
    prompt: str,
    client_ip: str,
    url: str,
    method: str,
    decision: tuple | None = None,
) -> None:
    """Second user Send of the same text must create its own Prompt Log row.

    Sub-500ms repeats are packet retries of the previous Send and stay one row.
    When decision is a remembered Block/Redact, the audit row must keep that action
    (ChatGPT retries after a hard Block were incorrectly logging Allowed).
    """
    key = _prompt_decision_key(domain, prompt)
    now = time.time()
    with _prompt_log_at_lock:
        prev = float(_prompt_log_at.get(key) or 0)
    if prev and (now - prev) <= _PROMPT_LOG_RETRY_S:
        return
    begin_prompt_send()
    log_prompt_async(platform, domain, prompt, client_ip, url, method, decision=decision)


def log_prompt_async(
    platform: str,
    domain: str,
    prompt: str,
    client_ip: str,
    url: str,
    method: str,
    decision: tuple | None = None,
) -> None:
    # Upload request whose body is just the file name (Gemini ProcessFile): not a prompt.
    if is_recent_extension_file_name(domain, prompt) or (
        "processfile" in (url or "").lower() and looks_like_file_name_prompt(prompt)
    ):
        return
    try:
        from extract_office_backend import classify_client_monitor

        mon = classify_client_monitor(domain)
        if mon == "app":
            if not is_apps_monitor_enabled(domain):
                return
        elif not is_monitored_ai_site(domain)[0]:
            return
    except Exception:
        pass

    send_id = current_prompt_send_id()

    def _run() -> None:
        # Post immediately so Prompt Logs show the Send at once. If the extension already
        # persisted this same send, skip the proxy row. Backend also merges the same send_id.
        try:
            if send_id:
                _prompt_send_tls.send_id = send_id
            if is_already_handled_by_extension(domain, prompt):
                note_prompt_logged(domain, prompt)
                return
            note_prompt_logged(domain, prompt)
            send_to_backend(platform, domain, prompt, client_ip, url, method, decision=decision)
        except Exception as exc:
            print(f"[Gateway Proxy] Prompt Log post failed: {exc}", flush=True)

    _wrap = globals().get("wrap_client_ctx")
    threading.Thread(target=_wrap(_run) if _wrap else _run, daemon=True).start()


def is_noise_host(host: str) -> bool:
    """Skip analytics / CDN / challenge hosts that are not under an admin Target.

    cdn./assets./static. prefixes are noise only when the host is not the
    domain the admin added and not a subdomain of one. Otherwise a parent
    domain would hide its real upload and API hosts.
    """
    h = (host or "").lower().strip(".")
    if not h:
        return True
    bare = h[4:] if h.startswith("www.") else h
    with _cache_lock:
        domains = list(_cached_domains.keys())
    for domain in domains:
        d = (domain or "").lower().strip(".")
        if d.startswith("www."):
            d = d[4:]
        if not d:
            continue
        if bare == d or bare.endswith("." + d):
            return False
    if h.startswith(NOISE_HOST_PREFIXES) or bare.startswith(NOISE_HOST_PREFIXES):
        return True
    if "cdn-cgi" in h or h.startswith("count.") or bare.startswith("count."):
        return True
    return False


def _path_has_ignore_pattern(path: str) -> bool:
    """Match ignore tokens as path segments, not substrings (/event must not match /event-stream)."""
    p = (path or "").lower().split("?", 1)[0]
    if not p:
        return False
    for n in IGNORE_PATH_PATTERNS:
        n = (n or "").lower()
        if not n:
            continue
        token = n.strip("/")
        if not token:
            continue
        idx = 0
        while True:
            idx = p.find(token, idx)
            if idx < 0:
                break
            before_ok = idx == 0 or p[idx - 1] in "/._-"
            after_idx = idx + len(token)
            after_ok = after_idx >= len(p) or p[after_idx] in "/?._-"
            if before_ok and after_ok:
                return True
            idx += 1
    return False


def _is_messages_conversation_path(path: str) -> bool:
    """ChatGPT/OpenAI-style API paths — hostname not required."""
    p = (path or "").lower().split("?", 1)[0]
    if "prepare" in p or "autocomplet" in p or "implicit" in p:
        return False
    if any(m in p for m in _GENERIC_UPLOAD_PATH_MARKERS) or "/files" in p or "/upload" in p or "/attachments" in p:
        return False
    return (
        "/conversation" in p
        or "/messages" in p
        or "/chat/completions" in p
        or "/backend-api/conversation" in p
        or "/backend-anon/conversation" in p
    )


def _path_has_chat_marker(path: str) -> bool:
    """True when path matches a generic chat-submit marker (any monitored domain)."""
    p = (path or "").lower().split("?", 1)[0]
    if not p:
        return False
    # Sentinel / prepare / init are not user Sends — never treat as chat markers.
    if "/sentinel/" in p or p.endswith("/prepare") or "/prepare/" in p or p.endswith("/init"):
        return False
    # Short markers like "/chat" must not match inside "chat-requirements".
    _boundary_markers = {
        "/chat", "/query", "/ask", "/stream", "/submit", "/reply", "/predict",
        "/respond", "/inference", "/assistant", "/prompt", "/generate",
    }
    for marker in CHAT_PATH_MARKERS:
        m = marker.lower()
        if m not in p:
            continue
        if m in _boundary_markers:
            idx = 0
            while True:
                idx = p.find(m, idx)
                if idx < 0:
                    break
                end = idx + len(m)
                if end == len(p) or p[end] in "/?#":
                    return True
                idx = end
            continue
        return True
    return False


def _looks_like_messages_parts_body(text: str, body_bytes: bytes = b"") -> bool:
    """ChatGPT/OpenAI conversation JSON or protobuf — detected from body, not hostname."""
    t = (text or "").strip()
    if t:
        if '"conversation_id"' in t or '"parent_message_id"' in t:
            return True
        if '"messages"' in t and any(x in t for x in ('"author"', '"content_type"', '"parts"')):
            return True
    data = body_bytes or b""
    if len(data) >= 8 and data[0] < 32 and data[0] not in (10, 13):
        return True
    return False


def is_chat_path(path: str, host: str = "", body: str = "") -> bool:
    """True when URL path/body looks like a chat/prompt submit on an admin-monitored domain.

    No product hostname lists — only path markers and request body shape.
    Caller must already have verified the host via detect_target().
    """
    p = (path or "").lower().split("?", 1)[0]
    body = body or ""
    if _path_has_ignore_pattern(p):
        return False
    if p and NOISE_EXTENSIONS.search(p):
        return False
    if "prepare" in p or "autocomplet" in p or "implicit" in p:
        return False

    if is_batchexecute_chat_submit(p, body):
        return True
    if is_event_send_chat_submit(p, body):
        return True
    if is_rest_sse_ask_submit(p, body):
        return True
    if _is_messages_conversation_path(p) or _looks_like_messages_parts_body(body):
        return True
    if _path_has_chat_marker(p):
        return True

    # Custom AI: only structured send payloads, not every POST.
    if body.strip() and (body.lstrip().startswith(("{", "[")) or "\x1e" in body):
        data = _loads_json_maybe_signalr(body)
        if isinstance(data, dict) and _body_has_user_send_payload(data):
            return True
        if isinstance(data, list) and any(
            isinstance(item, dict) and _body_has_user_send_payload(item) for item in data
        ):
            return True
    return False


def is_batchexecute_chat_submit(path: str, body: str = "") -> bool:
    """True only for the HTTP call that carries the user's typed Gemini prompt on Send.

    StreamGenerate / GenerateContent / chat batchexecute (wXbdQc, vyAQhe, hR32Ce).
    Draft autosaves (aPya6c), sidebar history (k06x8e, ESY5D), and settings (umJEY)
    must NOT be treated as chat submits — otherwise prompts block prematurely while typing.
    """
    path_l = (path or "").lower()
    compact = path_l.replace("_", "")
    if "streamgenerate" in compact or "generatecontent" in compact:
        return True

    if "batchexecute" in path_l and body:
        body_dec = urllib.parse.unquote(body) if "%" in body else body
        # Non-chat background RPCs: draft autosave, sidebar list, conversation loader, user settings,
        # telemetry, Google Chat (Dynamite) sync, Flow sandbox chrome.
        non_chat_rpcs = (
            "aPya6c", "k06x8e", "ESY5D", "umJEY", "VxUbXb", "xyhAld", "GmailHttp",
            "L5adhe", "o30O0e", "mKgD2d", "xbfOee", "r9d32d", "G8uTld", "log2", "playlog",
            # Dynamite / Chat space open+sync (was false-predicting dm/<spaceId>)
            "uQwtvc",
            # Flow / AiSandbox Angular chrome (PAGE_VIEW, projects/*, prefs)
            "xI9TVb", "UpteDb", "jHPbke", "WuwhI",
        )
        for rpc in non_chat_rpcs:
            if rpc in body or rpc in body_dec or rpc.lower() in path_l:
                return False

        # Chat send RPCs (query param or body, case-insensitive)
        chat_rpcs = (
            "wXbdQc", "vyAQhe", "hR32Ce", "StreamGenerate", "GenerateContent",
            "otAQvf", "f6B7Re", "u0s7Td", "mK44yd", "qXbBfe", "wQ49ae", "cMcP0b",
            "ImageFX", "MusicFX", "VideoFX", "GenerateImages", "StreamGenerateImages",
        )
        body_low = body.lower()
        if any(rpc in body or rpc in body_dec or rpc.lower() in path_l or rpc.lower() in body_low for rpc in chat_rpcs):
            return True

        if ("f.req=" in body or "f.req=" in body_dec) and ("StreamGenerate" in body or "StreamGenerate" in body_dec):
            return True

        # Workspace / Labs UIs share batchexecute but are not Gemini StreamGenerate.
        # Never use extract-fallback here — it promoted space IDs / PAGE_VIEW into Prompt Logs.
        if any(
            m in path_l
            for m in (
                "dynamite",
                "aisandbox",
                "hangouts",
                "chat.google",
                "mail.google",
                "flow.google",
            )
        ):
            return False

        # Fallback: if it has f.req and extract_batchexecute_prompt finds a non-empty user prompt:
        try:
            fn = globals().get("extract_batchexecute_prompt")
            if fn:
                p = fn(body)
                if (
                    p
                    and len(p.strip()) >= 1
                    and p.strip().lower() not in ("null", "true", "false", "undefined", "none", "ping", "pong")
                    and not globals().get("_is_google_wire_blob", lambda x: False)(p)
                    and not globals().get("_is_api_route_or_event_crumb", lambda x: False)(p)
                    and not p.strip().lower().startswith(("gemini-1.", "gemini-2.", "gemini-pro", "gemini-flash"))
                    and "/contrib" not in p.strip().lower()
                    and "contrib_service" not in p.strip().lower()
                ):
                    return True
        except Exception:
            pass

    return False


def _is_api_route_or_event_crumb(text: str) -> bool:
    """True for UI/API route crumbs mistaken for typed prompts on any Target domain.

    Examples that must NEVER enter Prompt Logs:
      dm/227nyaAAAAE   (Google Chat space id)
      userPreferences/ projects/*   (Flow routes)
      PAGE_VIEW MEDIA_GENERATION    (analytics event enums)
      Dec 09 - 23:04               (Flow project title chrome)
    Real typed chat ("how are u", "613002", "hi") must stay False.
    """
    t = (text or "").strip()
    if not t:
        return False
    # Date/time project titles from Labs UI chrome (may contain spaces).
    if re.fullmatch(
        r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}"
        r"(?:\s*[-–]\s*\d{1,2}:\d{2}(?:\s*[AP]M)?)?",
        t,
        re.I,
    ):
        return True
    # SCREAMING_SNAKE event enums (PAGE_VIEW, MEDIA_GENERATION, …).
    # Letter-only segments — digits mean user text (LIVECHK_1047_BRAVE, EMP_12345), not analytics.
    if re.fullmatch(r"[A-Z][A-Z]*(?:_[A-Z]+)+", t) and len(t) >= 6:
        return True
    # Remaining heuristics are single-token route crumbs (no whitespace).
    if " " in t or "\n" in t:
        return False
    low = t.lower()
    if re.match(
        r"^(dm|spaces?|rooms?|userpreferences|projects?|users?|groups?|topics?|threads?)/",
        low,
    ):
        return True
    if low.endswith("/") and re.fullmatch(r"[a-z][a-z0-9_]*\/", low):
        return True
    if "*" in t and re.fullmatch(r"[a-z][a-z0-9_*/]*", low):
        return True
    return False


def _is_google_wire_blob(text: str) -> bool:
    """True for Gemini/Bard/Google encoded tokens and batchexecute RPCs — not normal user-typed text."""
    t = (text or "").strip()
    if not t:
        return False
    if _is_api_route_or_event_crumb(t):
        return True
    low_t = t.lower()
    if "/contrib_service" in low_t or "contrib_service" in low_t or "/contrib/" in low_t:
        return True
    if re.fullmatch(r"gemini[-\d\.]+[a-z0-9\-]*", low_t) or low_t.startswith(("gemini-1.", "gemini-2.", "gemini-pro", "gemini-flash", "gemini-ultra", "gemini-nano")):
        return True
    if low_t in ("@ upload_attachment", "@upload_attachment", "upload_attachment") or low_t.startswith(("@ upload_attachment", "@upload_attachment", "upload_attachment")):
        return True
    if any(m in low_t for m in ("openxmlformats", "wordprocessingml", "spreadsheetml", "presentationml", "2fvnd.")):
        return True
    if (
        t.startswith(("[null,", '[[["', "[[[", "[[null,", '["[["', '["[', '["contrib', '["/contrib'))
        or "f.req=" in t
        or "/contrib_service" in t
        or "contrib_service" in t
        or "/contrib/" in t
        or "/contrib service" in t
        or "/contrib service/ttl id" in t
        or "[null,[[" in t
        or t.startswith('[null,"[[[')
        or t.startswith("[null,'[[[")
    ):
        return True
    # Settings/feature-flag RPC fragments cut mid-string, e.g. invite_friends","45654979":true,...
    # (starts with a bare identifier then a stray closing quote; pasted JSON starts with { [ or ").
    if re.match(r'^[A-Za-z_][\w.\-]*"\s*[,:\]]', t):
        return True
    if re.search(r'"\d{5,}"\s*:\s*(?:true|false|null|-?\d|\[|\{|")', t):
        return True
    # Batchexecute / protobuf fragment markers.
    if t.startswith("%.") or re.match(r"^%[.\w@\s]+\[", t) or "[null,[[" in t:
        return True
    if any(rpc in t for rpc in ("xyhAld", "umJEY", "k06x8e", "wrb.fr", "batchexecute", "ESY5D", "VxUbXb", "aPya6c", "GmailHttp")):
        return True
    if t.startswith("gAAAA") or '"p":"gAAAA' in t:
        return True
    # CAMShQ8... / CAES... protobuf-ish conversation blobs
    if re.match(r"^CA[A-Z][A-Za-z0-9_-]{10,}", t):
        return True
    # Google session/turn tokens with timestamp suffix.
    if re.search(r":[0-9]{10,16}$", t) and len(t) >= 20:
        return True
    if t.startswith("A0vx") or re.match(r"^A0vx[A-Za-z0-9_-]+", t):
        return True
    if " " in t or "\n" in t:
        return False
    # Phone numbers, math, and symbol prompts are typed text on any domain.
    if _is_typed_numeric_prompt(t) or _is_digit_heavy_user_text(t) or _is_symbol_prompt(t):
        return False
    # Opaque tokens with punctuation (session ids), not Hello123 / passwords
    if re.search(r"[)(\]\[{}|;:]", t) and len(t) >= 8:
        return True
    # Long mixed-case alnum session ids only (keep short typed tokens like Hello123)
    if len(t) >= 16 and re.fullmatch(r"[A-Za-z0-9_-]+", t):
        has_u = any(c.isupper() for c in t)
        has_l = any(c.islower() for c in t)
        has_d = any(c.isdigit() for c in t)
        if has_u and has_l and has_d:
            return True
    if len(t) >= 24 and re.fullmatch(r"[A-Za-z0-9_\-+/=]+", t):
        if any(c.isupper() for c in t) and any(c.islower() for c in t):
            if "/" in t or "+" in t or "-" in t or "_" in t or t.endswith("="):
                return True
    return False


# The checks below run on whole file bodies too. One Python step per character took seconds on
# a 2 MB log and blocked every other upload, so they use C-speed string and regex calls.
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _count_digits(t: str) -> int:
    if t.isascii():
        return sum(map(t.count, "0123456789"))
    return sum(1 for c in t if c.isdigit())


def _is_sharepoint_item_id(text: str) -> bool:
    """Copilot / SharePoint library item ids (SP0_HEX…) — never user-typed chat."""
    t = (text or "").strip()
    if not t:
        return False
    # Pure drive-item token (often ends with !s + more id chars — `s` is not hex).
    if re.fullmatch(r"SP[0-9]_[A-Za-z0-9._!-]{8,}", t):
        return True
    # Drive-item + filename blob: "SP0_HEX!sHEX realname.pdf" (Prompt Log noise).
    if re.match(r"^SP[0-9]_[A-Za-z0-9._!-]{8,}\s+\S+", t):
        return True
    return False


def strip_sharepoint_drive_item_prefix(text: str) -> str:
    """Pull the real filename out of Copilot 'SP0_…!s… Name.pdf' labels."""
    t = (text or "").strip()
    if not t:
        return ""
    # Copilot labels: "SP0_<id>!s<id> Report.pdf" — keep only the real filename.
    m = re.match(r"^SP[0-9]_[A-Za-z0-9._!-]{8,}\s+(.+)$", t)
    if m:
        return (m.group(1) or "").strip()
    if re.fullmatch(r"SP[0-9]_[A-Za-z0-9._!-]{8,}", t):
        return ""
    return t


def _is_digit_heavy_user_text(text: str) -> bool:
    """Mostly digits (OTP / ID / number+light separators) — always treat as user prompt."""
    t = (text or "").strip()
    if not t:
        return False
    # Hex UUIDs / action tokens are wire IDs, not user numbers
    if re.fullmatch(r"(\$a?|\$)?[0-9a-fA-F]{4,16}(?:-[0-9a-fA-F]{4,16}){2,6}", t, re.I):
        return False
    # SharePoint item ids are hex-heavy and must not count as OTPs / numeric prompts.
    if _is_sharepoint_item_id(t):
        return False
    digits = _count_digits(t)
    if digits < 1:
        return False
    return digits / len(t) >= 0.55


def _is_typed_numeric_prompt(text: str) -> bool:
    """User-typed digits / numeric IDs — keep as prompts (do not classify as opaque wire)."""
    t = (text or "").strip()
    if not t:
        return False
    if _is_sharepoint_item_id(t):
        return False
    if t.isdigit():
        return True
    if _is_digit_heavy_user_text(t):
        return True
    # Formatted numbers: +91 98765-43210, (555) 123-4567, 12-=-34
    if re.fullmatch(r"[\d\s\-+().=/]{3,200}", t):
        digits = _count_digits(t)
        return digits >= 3
    return False


def _is_symbol_prompt(text: str) -> bool:
    """Typed symbols / code / math — predict on every added domain, any length."""
    t = (text or "").strip()
    if not t or len(t) > 200_000:
        return False
    if "://" in t or t.lower().startswith("www."):
        return False
    if re.fullmatch(r"(\$a?|\$)?[0-9a-fA-F]{4,16}(?:-[0-9a-fA-F]{4,16}){2,6}", t, re.I):
        return False
    letters = sum(1 for c in t if c.isalpha())
    syms = sum(1 for c in t if not c.isalnum() and not c.isspace())
    if syms < 1:
        return False
    if re.match(r"^[a-z]{2}[-_][A-Za-z]{2,4}", t, re.IGNORECASE):
        return False
    if letters == 0:
        return True
    if len(t) <= 48 and not (letters >= 12 and syms <= 1):
        return True
    return False


# Unambiguous transport/boolean crumbs only.
# Never list words users type (ok/hi/set/ready/ack/sync/me/help/…).
# Non-chat bootstrap is filtered in should_predict when path is not a chat Send.
_CONTROL_PLANE_PROMPT_TOKENS = frozenset({
    "ping", "pong", "heartbeat",
    "true", "false", "none", "null", "undefined",
})


_FILE_EXTENSION_RE = re.compile(
    r"\.(?:pdf|docx?|xlsx?|pptx?|csv|txt|png|jpe?g|gif|webp|zip|rar|7z|"
    r"mp3|mp4|wav|m4a|mov|avi|json|xml|html?|md|rtf|odt|ods|ppt)(?:\s|$)",
    re.IGNORECASE,
)


def _looks_like_filename_only(text: str) -> bool:
    """True when extracted text is only an attachment filename — not user chat."""
    t = (text or "").strip()
    if not t or " " in t or "\n" in t or len(t) > 240:
        return False
    try:
        float(t)
        return False
    except ValueError:
        pass
    if not re.search(r"\.[a-z0-9]{2,8}$", t, re.IGNORECASE):
        return False
    if _FILE_EXTENSION_RE.search(t):
        return True
    return bool(re.fullmatch(r"[\w\-.]+\.[a-z0-9]{2,8}", t, re.IGNORECASE))


# Websites are admin-driven: only Gemini + Copilot are hardcoded. Every other AI site is
# recognised because the admin added it as a Target (website or app), never by name.
_AI_CHAT_HOST_HINTS = (
    "gemini.google.com", "bard.google.com", "copilot.microsoft.com", "copilot.cloud.microsoft",
    "m365.cloud.microsoft", "cloud.microsoft", "bing.com",
)


def _host_is_admin_target(host: str) -> bool:
    """True when host is (a subdomain of) any admin Target Website or Target App."""
    for fn_name in ("is_monitored_ai_site", "is_apps_monitor_enabled"):
        try:
            res = globals()[fn_name](host)
            if (res[0] if isinstance(res, tuple) else res):
                return True
        except Exception:
            continue
    try:
        h = (host or "").lower().strip(".")
        if h.startswith("www."):
            h = h[4:]
        for d in list(get_target_domains() or {}):
            dd = (d or "").lower().strip(".")
            if "://" in dd:
                dd = dd.split("://", 1)[1]
            dd = dd.split("/", 1)[0]
            if dd.startswith("www."):
                dd = dd[4:]
            if dd and (h == dd or h.endswith("." + dd)):
                return True
    except Exception:
        pass
    return False


def _is_ai_chrome_url(text: str) -> bool:
    """True when the string is only an AI-site page URL (chatgpt.com/c/<id>, gemini.google.com/app/<id>,
    copilot.cloud.microsoft/chat?f=...), with or without scheme - never typed chat.
    "AI site" = Gemini/Copilot hosts or any admin Target (no per-site hardcode)."""
    t = (text or "").strip()
    if not t or len(t) > 600 or re.search(r"\s", t):
        return False
    cand = t if re.match(r"^[a-z][a-z0-9+.\-]*://", t, re.I) else "https://" + t
    try:
        u = urllib.parse.urlparse(cand)
    except Exception:
        return False
    host = (u.hostname or "").lower()
    if not host or "." not in host:
        return False
    if any(host == h or host.endswith("." + h) for h in _AI_CHAT_HOST_HINTS):
        return True
    return _host_is_admin_target(host)


def _is_clear_protocol_junk(text: str) -> bool:
    """True only for multipart / challenge / IDE binary — not normal typed chat."""
    t = (text or "").strip()
    if not t:
        return True
    if _is_google_wire_blob(t) or _is_opaque_wire_blob(t):
        return True
    low_head = t[:80].lower()
    if (
        "webkitformboundary" in low_head
        or t.startswith("------")
        or "content-disposition: form-data" in t[:500].lower()
        or "multipart/form-data" in t[:200].lower()
    ):
        return True
    if t.startswith("gAAAA") or '"p":"gAAAA' in t:
        return True
    if _is_ai_chrome_url(t):
        return True
    if _looks_like_filename_only(t):
        return True
    # Real binary/IDE soup — but never reject digit-heavy user strings.
    if _is_digit_heavy_user_text(t) or _is_typed_numeric_prompt(t):
        return False
    if _looks_like_binary_or_wire_garbage(t):
        return True
    return False


def _is_session_token_text(text: str) -> bool:
    """Long hex session/file tokens are not a typed prompt. Digit-only text still is."""
    t = (text or "").strip()
    if not t or any(ch.isspace() for ch in t) or len(t) < 24 or t.isdigit():
        return False
    return bool(re.match(r"^[0-9a-fA-F]{32,}=", t))


def _is_opaque_wire_blob(text: str) -> bool:
    """Encoded wire/session tokens (Copilot/Bing base64url, Gemini blobs) — not typed chat."""
    t = (text or "").strip()
    if not t:
        return True
    if _is_session_token_text(t):
        return True
    if _is_google_wire_blob(t):
        return True
    # SharePoint / Copilot library item ids (SP0_HEX…, SP1_…) — never Prompt Log text.
    # Shorter than 32 chars used to slip past the generic opaque-token heuristic.
    if _is_sharepoint_item_id(t):
        return True
    if (t.startswith('{"type":"action"') or t.startswith('{"type": "action"')) and ("_dd" in t or "format_version" in t):
        return True
    if t.startswith("{") and '"_dd":' in t:
        return True
    if t.startswith(("{", "[")):
        return False
    # UUID or React Flight Action ID token e.g. $a74604b4-54f3-43da-8962-990f7883a6ad, $542aef20-... or 74604b4-54f3-...
    if re.fullmatch(r"(\$a?|\$)?[0-9a-fA-F]{4,16}(?:-[0-9a-fA-F]{4,16}){2,6}", t, re.I):
        return True
    if t.startswith(("$a", "$@", "$F", "$L", "$")) and len(t) >= 16 and " " not in t and "-" in t:
        return True
    if _is_typed_numeric_prompt(t) or _is_digit_heavy_user_text(t):
        return False
    if not t or len(t) < 8:
        return False
    # Single-token opaque blobs (no whitespace)
    if " " not in t and "\n" not in t and len(t) >= 20:
        if re.fullmatch(r"\$?[A-Za-z0-9_\-+/=]+", t):
            # Mostly-digit IDs / number+separator prompts are user text.
            if t.isdigit() or _count_digits(t) >= int(len(t) * 0.55):
                return False
            if "/" in t or "+" in t or t.endswith("="):
                return True
            if len(t) >= 32 and not re.search(r"[aeiouAEIOU]{2}", t):
                return True
    return _looks_like_binary_or_wire_garbage(t)


def _looks_like_binary_or_wire_garbage(text: str) -> bool:
    """Reject Cursor/IDE/binary decode soup that is not a real user-typed prompt.

    Examples that must NOT enter Prompt Logs:
      Rp];$u\\OVoT]xy 9+)*wlTP-
      X*L$( rF2D:TvJxf<
      Cursor.exe*@c8df43df32fdc3daf238c2dba17c9acbfa6a6066…
      (Intel(R) Core(TM) i7-8850H CPU @ 2.60GHz
    """
    t = (text or "").strip()
    if not t:
        return True
    if t.startswith(("{", "[")) and (t.endswith(("}", "]")) or len(t) > 10):
        return False
    low = t.lower()

    # Cursor / IDE exe attestation + content hashes (not typed chat)
    if "cursor.exe" in low or re.search(r"(?i)\b[\w.-]+\.exe\*@", t):
        return True
    if ".exe" in low and "@" in t and re.search(r"@[a-f0-9]{24,}", t, re.I):
        return True
    # Hardware / agent telemetry fragments
    if "intel(r)" in low or "core(tm)" in low:
        return True
    if "cpu @" in low and "ghz" in low:
        return True
    if re.search(r"(?i)\b(?:amd|intel|qualcomm|apple)\b.+\b(?:cpu|gpu|mhz|ghz)\b", t) and len(t) < 120:
        return True
    # Long *@hex blobs (even without .exe)
    if "*" in t and "@" in t and len(t) >= 40:
        hexish = sum(map(t.count, "0123456789abcdefABCDEF"))
        if hexish / len(t) >= 0.5:
            return True

    # Control characters (except tab / LF / CR)
    if _CONTROL_CHAR_RE.search(t):
        return True
    # Replacement-char mojibake only — NEVER treat Tamil/Chinese/Arabic/etc. as garbage.
    # (Previously ord>127 ≥12% silently dropped non-English Prompt Logs on every Target.)
    if "\ufffd" in t and t.count("\ufffd") / max(len(t), 1) >= 0.08:
        return True

    # Everything else is a real prompt: any language, and symbols or punctuation of any length.
    return False


def _is_ide_non_chat_noise(text: str, platform: str = "", domain: str = "") -> bool:
    """Binary / wire garbage that must never be evaluated or logged as a prompt (any host)."""
    return _looks_like_binary_or_wire_garbage(text)


def _looks_like_document_body_dump(text: str) -> bool:
    """True when extracted chat text is likely full file/resume content, not a user caption.

    Keep this STRICT — short user prompts that mention "skills" / "education" must
    still predict. Only long multi-marker dumps are treated as file body noise.
    """
    t = (text or "").strip()
    if not t:
        return False
    # Length alone is not a file dump. A long ChatGPT paste is still the prompt.
    low = t.lower()
    # PDF / doc dumps often embed credentials or multiple emails — not a user caption.
    if len(t) >= 220 and re.search(r"password\s*[:=]", low) and re.search(r"@\S+\.\S+", t):
        return True
    if t.count("@") >= 3 and len(t) >= 160:
        return True
    resume_markers = (
        "account details", "work experience", "education", "curriculum vitae",
        "objective", "professional summary", "skills", "certification",
        "report information", "account number", "category policy",
    )
    hits = sum(1 for m in resume_markers if m in low)
    # Require several resume markers AND a long body — never drop a short chat prompt.
    return hits >= 3 and len(t) >= 400


_NON_USER_CONTENT_PART_TYPES = frozenset({
    "document", "image", "file", "input_image", "input_file",
    "audio", "input_audio", "voice", "tool_result", "tool_use", "image_url",
})


def _is_file_content_part(part: dict) -> bool:
    """True for Claude/ChatGPT multimodal blocks that carry file bytes or extracted doc text."""
    if not isinstance(part, dict):
        return False
    ptype = str(part.get("type") or "").lower()
    if ptype in _NON_USER_CONTENT_PART_TYPES:
        return True
    ct = str(part.get("content_type") or "").lower()
    if ct in ("file", "image", "audio", "video", "document"):
        return True
    if part.get("extracted_content"):
        return True
    if part.get("file_id") or part.get("asset_pointer"):
        return True
    src = part.get("source")
    if isinstance(src, dict) and str(src.get("type") or "").lower() in ("base64", "url", "file", "content"):
        if ptype in ("document", "image", "file", "") or src.get("media_type"):
            return True
    return False


def is_event_send_chat_submit(path: str, body: str = "") -> bool:
    """True only for Copilot/Bing/Edge chat submit — not telemetry, attach-ack, or ping.

    `/c/api/chat` is a long-lived WebSocket URL. Path alone is never a Send.
    """
    fn_inject = globals().get("_is_gateway_inject_frame")
    if fn_inject and fn_inject(body or ""):
        return False
    fn_copilot_send = globals().get("_copilot_frame_is_user_send")
    if fn_copilot_send and fn_copilot_send(body or ""):
        return True
    path_l = (path or "").lower().split("?", 1)[0]
    body_l = (body or "").lower()
    # Persistent chat WS: body already decided above.
    fn_persistent = globals().get("_is_persistent_chat_websocket")
    if fn_persistent and fn_persistent(path) and ("\x1e" in (body or "") or '"target":' in body_l or '"invocationid"' in body_l):
        return False
    if not path_l:
        return False
    if any(k in body_l for k in ('"action":"getuserproperties"', '"action":"getmigrationstatus"', '"action":"getispicassouser"', 'ic3product', 'copilotconsumer')):
        return False
    markers = (
        "getresponse", "createconversation", "/api/copilot",
        "edgesvc", "edgechat", "/c/api/chat",
    )
    if any(m in path_l for m in markers) and body_l:
        return True
    if "/chat" in path_l and "telemetry" not in path_l and "analytics" not in path_l and body_l:
        if '"event":"send"' in body_l or '"target":"chat"' in body_l:
            return True
    return False


def is_rest_sse_ask_submit(path: str, body: str = "") -> bool:
    """True only for Perplexity chat submit — not feed, auth, or telemetry."""
    path_l = (path or "").lower().split("?", 1)[0]
    body_l = (body or "").lower()
    if any(
        marker in path_l
        for marker in (
            "perplexity_ask", "/rest/sse", "/rest/thread", "/rest/entrypoint",
            "/rest/search", "/rest/chat", "/api/perplexity_ask",
            "/server-sent-events",
        )
    ):
        return True
    if "perplexity_ask" in body_l:
        return True
    if body_l and any(k in body_l for k in ('"query_str"', '"query"', '"user_query"', '"last_query"', '"search_query"')):
        if not any(x in body_l for x in ('"event":"ping"', '"type":"ping"', '"heartbeat"')):
            return True
    if body and body.lstrip().startswith("{"):
        try:
            data = json.loads(body)
        except Exception:
            data = None
        if isinstance(data, dict):
            if isinstance(data.get("query_str"), str) and data["query_str"].strip():
                return True
            params = data.get("params")
            if isinstance(params, dict):
                for key in ("query_str", "dsl_query", "query"):
                    val = params.get(key)
                    if isinstance(val, str) and val.strip():
                        return True
    if ("socket.io" in path_l or "/socket.io" in path_l) and re.match(r'^\d+(?:/[^,]*,\s*)?[\[\{]', body.strip()):
        return True
    return False

