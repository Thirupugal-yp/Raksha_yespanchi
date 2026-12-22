package handlers

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"slices"
	"strings"
	"time"

	"github.com/fasthttp/router"
	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/network"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework"
	"github.com/gateway/gateway/framework/configstore"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/encrypt"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/gateway/gateway/framework/modelcatalog"
	"github.com/gateway/gateway/framework/modelcatalog/datasheet"
	"github.com/gateway/gateway/framework/vectorstore"
	"github.com/gateway/gateway/plugins/compat"
	"github.com/gateway/gateway/plugins/semanticcache"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/valyala/fasthttp"
)

// securityHeaders is the list of headers that cannot be configured in allowlist/denylist
// These headers are always blocked for security reasons regardless of user configuration
var securityHeaders = []string{
	"authorization",
	"proxy-authorization",
	"cookie",
	"host",
	"content-length",
	"connection",
	"transfer-encoding",
	"x-api-key",
	"x-goog-api-key",
	"x-uf-api-key",
	"x-uf-vk",
}

func getPasswordPolicyFailures(password string) []string {
	failures := make([]string, 0, 5)
	hasUppercase := false
	hasLowercase := false
	hasDigit := false
	hasSpecial := false

	for i := 0; i < len(password); i++ {
		char := password[i]
		switch {
		case char >= 'A' && char <= 'Z':
			hasUppercase = true
		case char >= 'a' && char <= 'z':
			hasLowercase = true
		case char >= '0' && char <= '9':
			hasDigit = true
		default:
			hasSpecial = true
		}
	}

	if len(password) < 8 {
		failures = append(failures, "at least 8 characters")
	}
	if !hasUppercase {
		failures = append(failures, "one uppercase letter")
	}
	if !hasLowercase {
		failures = append(failures, "one lowercase letter")
	}
	if !hasDigit {
		failures = append(failures, "one number")
	}
	if !hasSpecial {
		failures = append(failures, "one special character")
	}

	return failures
}

// ConfigManager is the interface for the config manager
type ConfigManager interface {
	UpdateAuthConfig(ctx context.Context, authConfig *configstore.AuthConfig) error
	ReloadClientConfigFromConfigStore(ctx context.Context) error
	UpdateSyncConfig(ctx context.Context) error
	ForceReloadPricing(ctx context.Context) error
	UpdateDropExcessRequests(ctx context.Context, value bool)
	UpdateMCPToolManagerConfig(ctx context.Context, maxAgentDepth int, toolExecutionTimeoutInSeconds int, codeModeBindingLevel string, disableAutoToolInject bool) error
	ReloadPlugin(ctx context.Context, name string, path *string, pluginConfig any, placement *schemas.PluginPlacement, order *int) error
	RemovePlugin(ctx context.Context, name string) error
	ReloadProxyConfig(ctx context.Context, config *configstoreTables.GlobalProxyConfig) error
	ReloadHeaderFilterConfig(ctx context.Context, config *configstoreTables.GlobalHeaderFilterConfig) error
}

// ConfigHandler manages runtime configuration updates for Gateway.
// It provides endpoints to update and retrieve settings persisted via the ConfigStore backed by sql database.
type ConfigHandler struct {
	store         *lib.Config
	configManager ConfigManager
}

// NewConfigHandler creates a new handler for configuration management.
// It requires the Gateway client, a logger, and the config store.
func NewConfigHandler(configManager ConfigManager, store *lib.Config) *ConfigHandler {
	return &ConfigHandler{
		configManager: configManager,
		store:         store,
	}
}

// RegisterRoutes registers the configuration-related routes.
// It adds the `PUT /api/config` endpoint.
func (h *ConfigHandler) RegisterRoutes(r *router.Router, middlewares ...schemas.GatewayHTTPMiddleware) {
	r.GET("/api/config", lib.ChainMiddlewares(h.getConfig, middlewares...))
	r.PUT("/api/config", lib.ChainMiddlewares(h.updateConfig, middlewares...))
	r.POST("/api/config/metadata", lib.ChainMiddlewares(h.updateMetadata, middlewares...))
	r.GET("/api/version", lib.ChainMiddlewares(h.getVersion, middlewares...))
	r.GET("/api/proxy-config", lib.ChainMiddlewares(h.getProxyConfig, middlewares...))
	r.PUT("/api/proxy-config", lib.ChainMiddlewares(h.updateProxyConfig, middlewares...))
	r.GET("/api/vector-store-config", lib.ChainMiddlewares(h.getVectorStoreConfig, middlewares...))
	r.PUT("/api/vector-store-config", lib.ChainMiddlewares(h.updateVectorStoreConfig, middlewares...))
	r.POST("/api/pricing/force-sync", lib.ChainMiddlewares(h.forceSyncPricing, middlewares...))
}

// getVersion handles GET /api/version - Get the current version
func (h *ConfigHandler) getVersion(ctx *fasthttp.RequestCtx) {
	SendJSON(ctx, version)
}

// getConfig handles GET /config - Get the current configuration
func (h *ConfigHandler) getConfig(ctx *fasthttp.RequestCtx) {
	mapConfig := make(map[string]any)

	if query := string(ctx.QueryArgs().Peek("from_db")); query == "true" {
		if h.store.ConfigStore == nil {
			SendError(ctx, fasthttp.StatusServiceUnavailable, "config store not available")
			return
		}
		cc, err := h.store.ConfigStore.GetClientConfig(ctx)
		if err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError,
				fmt.Sprintf("failed to fetch config from db: %v", err))
			return
		}
		if cc != nil {
			mapConfig["client_config"] = cc.Redacted()
		}
		// Fetching framework config
		fc, err := h.store.ConfigStore.GetFrameworkConfig(ctx)
		if err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to fetch framework config from db: %v", err))
			return
		}
		normalizedFrameworkConfig, _, _ := lib.ResolveFrameworkPricingConfig(fc, nil)
		mapConfig["framework_config"] = *normalizedFrameworkConfig
	} else {
		mapConfig["client_config"] = h.store.ClientConfig.Redacted()
		normalizedFrameworkConfig, _, _ := lib.ResolveFrameworkPricingConfig(nil, h.store.FrameworkConfig)
		mapConfig["framework_config"] = *normalizedFrameworkConfig
	}
	if h.store.ConfigStore != nil {
		// Fetching governance config
		authConfig, err := h.store.ConfigStore.GetAuthConfig(ctx)
		if err != nil {
			logger.Warn("failed to get auth config from store: %v", err)
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to get auth config from store: %v", err))
			return
		}
		// Getting username and password from auth config
		// This username password is for the dashboard authentication
		if authConfig != nil {
			// For password, return SecretVar structure with redacted value
			// If from env, preserve env_var reference but clear value
			// If not from env, show <redacted> as the value
			var passwordSecretVar *schemas.SecretVar
			if authConfig.AdminPassword != nil && authConfig.AdminPassword.IsFromSecret() {
				passwordSecretVar = authConfig.AdminPassword.FullyRedacted()
			} else {
				passwordSecretVar = &schemas.SecretVar{
					Val: "<redacted>",
				}
			}
			mapConfig["auth_config"] = map[string]any{
				"admin_username": authConfig.AdminUserName,
				"admin_password": passwordSecretVar,
				"is_enabled":     authConfig.IsEnabled,
			}
		} else {
			// No auth config exists yet, return default empty SecretVar values
			mapConfig["auth_config"] = map[string]any{
				"admin_username": &schemas.SecretVar{},
				"admin_password": &schemas.SecretVar{},
				"is_enabled":     false,
			}
		}
	} else {
		mapConfig["auth_config"] = map[string]any{
			"admin_username": &schemas.SecretVar{},
			"admin_password": &schemas.SecretVar{},
			"is_enabled":     false,
		}
	}
	mapConfig["is_db_connected"] = h.store.ConfigStore != nil
	if h.store.EnvLabel != "" {
		mapConfig["env_label"] = h.store.EnvLabel
	}
	mapConfig["is_git_available"] = CheckGitAvailability()
	mapConfig["is_cache_connected"] = h.store.VectorStore != nil
	mapConfig["is_logs_connected"] = h.store.LogsStore != nil
	// Fetching proxy config
	if h.store.ConfigStore != nil {
		proxyConfig, err := h.store.ConfigStore.GetProxyConfig(ctx)
		if err != nil {
			logger.Warn("failed to get proxy config from store: %v", err)
		} else if proxyConfig != nil {
			// Redact password if present
			if proxyConfig.Password != "" {
				proxyConfig.Password = "<redacted>"
			}
			mapConfig["proxy_config"] = proxyConfig
		}
		// Fetching restart required config
		restartConfig, err := h.store.ConfigStore.GetRestartRequiredConfig(ctx)
		if err != nil {
			logger.Warn("failed to get restart required config from store: %v", err)
		} else if restartConfig != nil {
			mapConfig["restart_required"] = restartConfig
		}
		// Fetching UI/admin metadata blob (onboarding_dismissed, etc.).
		// This is a free-form key/value store that bypasses config.json sync.
		if metadata, err := h.store.ConfigStore.GetClientMetadata(ctx); err != nil {
			if !errors.Is(err, configstore.ErrNotFound) {
				logger.Warn("failed to get client metadata from store: %v", err)
			}
		} else if len(metadata) > 0 {
			mapConfig["metadata"] = metadata
		}
	}
	SendJSON(ctx, mapConfig)
}

// updateMetadata handles POST /api/config/metadata - merges a JSON object of
// key/value pairs into the ClientConfig metadata blob. Keys with a nil value
// are removed. Intended for UI/admin preferences (onboarding state, dismissed
// tooltips, etc.) and is auth-gated by the same middleware as the rest of /api/config.
func (h *ConfigHandler) updateMetadata(ctx *fasthttp.RequestCtx) {
	if h.store.ConfigStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "config store not available")
		return
	}
	var patch map[string]any
	if err := json.Unmarshal(ctx.PostBody(), &patch); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	if len(patch) == 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "patch body must contain at least one key")
		return
	}
	if err := h.store.ConfigStore.UpdateClientMetadata(ctx, patch); err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, fasthttp.StatusConflict, fmt.Sprintf("failed to update metadata: %v", err))
			return
		}
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to update metadata: %v", err))
		return
	}
	if raw, ok := patch["large_payload"]; ok {
		h.store.ApplyLargePayloadMetadata(raw)
	}
	SendJSON(ctx, map[string]any{"success": true})
}

// updateConfig updates the core configuration settings.
// Currently, it supports hot-reloading of the `drop_excess_requests` setting.
// Note that settings like `prometheus_labels` cannot be changed at runtime.
func (h *ConfigHandler) updateConfig(ctx *fasthttp.RequestCtx) {
	if h.store.ConfigStore == nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Config store not initialized")
		return
	}

	payload := struct {
		ClientConfig    configstore.ClientConfig               `json:"client_config"`
		FrameworkConfig configstoreTables.TableFrameworkConfig `json:"framework_config"`
		AuthConfig      *configstore.AuthConfig                `json:"auth_config"`
	}{}

	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}

	// Validate MCP external URL overrides up front — all validation runs against
	// cloned copies before any live pointer, plugin, or DB write is performed.
	if err := lib.ValidateBaseURL(payload.ClientConfig.MCPExternalClientURL.GetValue()); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("mcp_external_client_url %v", err))
		return
	}
	if payload.ClientConfig.AsyncJobResultTTL < 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "async_job_result_ttl must be 0 (default) or a positive number of seconds")
		return
	}
	if payload.ClientConfig.LogRetentionDays < 0 {
		logger.Warn("log_retention_days cannot be negative")
		SendError(ctx, fasthttp.StatusBadRequest, "log_retention_days cannot be negative")
		return
	}
	if payload.ClientConfig.MCPCodeModeBindingLevel != "" {
		if payload.ClientConfig.MCPCodeModeBindingLevel != string(schemas.CodeModeBindingLevelServer) && payload.ClientConfig.MCPCodeModeBindingLevel != string(schemas.CodeModeBindingLevelTool) {
			logger.Warn("mcp_code_mode_binding_level must be 'server' or 'tool'")
			SendError(ctx, fasthttp.StatusBadRequest, "mcp_code_mode_binding_level must be 'server' or 'tool'")
			return
		}
	}

	// Snapshot current ClientConfig by value so failed validation or persistence
	// never leaves h.store.ClientConfig partially mutated in memory.
	var currentSnapshot configstore.ClientConfig
	if h.store.ClientConfig != nil {
		currentSnapshot = *h.store.ClientConfig
	}
	updatedSnapshot := currentSnapshot
	currentConfig := &currentSnapshot
	updatedConfig := &updatedSnapshot

	// Validate the inbound MCP auth mode against the allowed enum
	// (config.schema.json is the source of truth: headers | both | oauth).
	switch payload.ClientConfig.MCPServerAuthMode {
	case "", configstoreTables.MCPServerAuthModeHeaders, configstoreTables.MCPServerAuthModeBoth, configstoreTables.MCPServerAuthModeOAuth:
		// valid; empty means the field was omitted from a partial update
	default:
		SendError(ctx, fasthttp.StatusBadRequest, "mcp_server_auth_mode must be one of: headers, both, oauth")
		return
	}

	effectiveAuthMode := payload.ClientConfig.MCPServerAuthMode
	if effectiveAuthMode == "" {
		effectiveAuthMode = currentConfig.MCPServerAuthMode
	}
	effectiveOAuth2Config := currentConfig.OAuth2ServerConfig
	if payload.ClientConfig.OAuth2ServerConfig != nil {
		effectiveOAuth2Config = payload.ClientConfig.OAuth2ServerConfig
	}
	if effectiveOAuth2Config != nil &&
		effectiveOAuth2Config.DisableVKIdentity &&
		effectiveAuthMode != configstoreTables.MCPServerAuthModeOAuth {
		SendError(ctx, fasthttp.StatusBadRequest, "disable_vk_identity is only valid when mcp_server_auth_mode is oauth")
		return
	}
	if effectiveOAuth2Config != nil &&
		effectiveOAuth2Config.AuthCodeTTL > configstoreTables.MaxAuthCodeTTL {
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("auth_code_ttl must not exceed %d seconds (15 minutes)", configstoreTables.MaxAuthCodeTTL))
		return
	}

	headerFilterChanged := !headerFilterConfigEqual(payload.ClientConfig.HeaderFilterConfig, currentConfig.HeaderFilterConfig)
	if headerFilterChanged {
		if err := validateHeaderFilterConfig(payload.ClientConfig.HeaderFilterConfig); err != nil {
			logger.Warn("invalid header filter config: %v", err)
			SendError(ctx, fasthttp.StatusBadRequest, err.Error())
			return
		}
	}

	// Validating framework config on a cloned copy up front. URLs are only
	// re-checked when they differ from the stored value.
	storedFramework, err := h.store.ConfigStore.GetFrameworkConfig(ctx)
	if err != nil {
		logger.Warn("failed to get framework config from store: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to get framework config from store: %v", err))
		return
	}
	if payload.FrameworkConfig.PricingURL != nil && strings.TrimSpace(*payload.FrameworkConfig.PricingURL) == "" {
		payload.FrameworkConfig.PricingURL = gateway.Ptr(modelcatalog.DefaultPricingURL)
	}
	if payload.FrameworkConfig.PricingURL != nil && *payload.FrameworkConfig.PricingURL != modelcatalog.DefaultPricingURL &&
		(storedFramework == nil || storedFramework.PricingURL == nil || *storedFramework.PricingURL != *payload.FrameworkConfig.PricingURL) {
		if err := checkURLAccessibility(*payload.FrameworkConfig.PricingURL); err != nil {
			logger.Warn("failed to check the accessibility of the pricing URL: %v", err)
			SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("failed to check the accessibility of the pricing URL: %v", err))
			return
		}
	}
	if payload.FrameworkConfig.ModelParametersURL != nil && *payload.FrameworkConfig.ModelParametersURL != "" && *payload.FrameworkConfig.ModelParametersURL != modelcatalog.DefaultModelParametersURL &&
		(storedFramework == nil || storedFramework.ModelParametersURL == nil || *storedFramework.ModelParametersURL != *payload.FrameworkConfig.ModelParametersURL) {
		if err := checkURLAccessibility(*payload.FrameworkConfig.ModelParametersURL); err != nil {
			logger.Warn("failed to check the accessibility of the model parameters URL: %v", err)
			SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("failed to check the accessibility of the model parameters URL: %v", err))
			return
		}
	}
	if payload.FrameworkConfig.PricingSyncInterval != nil && *payload.FrameworkConfig.PricingSyncInterval <= 0 {
		logger.Warn("pricing sync interval must be greater than 0")
		SendError(ctx, fasthttp.StatusBadRequest, "pricing sync interval must be greater than 0")
		return
	}
	if payload.FrameworkConfig.MCPLibraryURL != nil && *payload.FrameworkConfig.MCPLibraryURL != "" && *payload.FrameworkConfig.MCPLibraryURL != modelcatalog.DefaultMCPLibraryURL {
		storedMCPLibraryURL := ""
		if storedFramework != nil && storedFramework.MCPLibraryURL != nil {
			storedMCPLibraryURL = *storedFramework.MCPLibraryURL
		}
		incomingMCPLibraryURL := *payload.FrameworkConfig.MCPLibraryURL
		if err := checkURLAccessibility(incomingMCPLibraryURL); err != nil {
			if incomingMCPLibraryURL == storedMCPLibraryURL {
				logger.Warn("stored MCP library URL is unreachable (%v); resetting to default catalog", err)
				payload.FrameworkConfig.MCPLibraryURL = gateway.Ptr("")
			} else {
				logger.Warn("failed to check the accessibility of the MCP library URL: %v", err)
				SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("failed to check the accessibility of the MCP library URL: %v", err))
				return
			}
		}
	}
	if payload.FrameworkConfig.MCPLibrarySyncInterval != nil && *payload.FrameworkConfig.MCPLibrarySyncInterval <= 0 {
		logger.Warn("MCP library sync interval must be greater than 0")
		SendError(ctx, fasthttp.StatusBadRequest, "MCP library sync interval must be greater than 0")
		return
	}

	var nextFramework *configstoreTables.TableFrameworkConfig
	if storedFramework != nil {
		cp := *storedFramework
		nextFramework = &cp
	} else {
		nextFramework = &configstoreTables.TableFrameworkConfig{
			ID:                     0,
			PricingURL:             gateway.Ptr(modelcatalog.DefaultPricingURL),
			PricingSyncInterval:    gateway.Ptr(int64(modelcatalog.DefaultSyncInterval.Seconds())),
			ModelParametersURL:     gateway.Ptr(modelcatalog.DefaultModelParametersURL),
			MCPLibraryURL:          gateway.Ptr(modelcatalog.DefaultMCPLibraryURL),
			MCPLibrarySyncInterval: gateway.Ptr(int64(modelcatalog.DefaultSyncInterval.Seconds())),
		}
	}
	if nextFramework.PricingURL == nil {
		nextFramework.PricingURL = gateway.Ptr(modelcatalog.DefaultPricingURL)
	}
	if nextFramework.PricingSyncInterval == nil {
		nextFramework.PricingSyncInterval = gateway.Ptr(int64(modelcatalog.DefaultSyncInterval.Seconds()))
	}
	if nextFramework.ModelParametersURL == nil {
		nextFramework.ModelParametersURL = gateway.Ptr(modelcatalog.DefaultModelParametersURL)
	}
	if nextFramework.MCPLibraryURL == nil {
		nextFramework.MCPLibraryURL = gateway.Ptr(modelcatalog.DefaultMCPLibraryURL)
	}
	if nextFramework.MCPLibrarySyncInterval == nil {
		nextFramework.MCPLibrarySyncInterval = gateway.Ptr(int64(modelcatalog.DefaultSyncInterval.Seconds()))
	}

	shouldReloadFrameworkConfig := false
	if payload.FrameworkConfig.PricingURL != nil && *payload.FrameworkConfig.PricingURL != *nextFramework.PricingURL {
		if err := checkURLAccessibility(*payload.FrameworkConfig.PricingURL); err != nil {
			logger.Warn("failed to check the accessibility of the pricing URL: %v", err)
			SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("failed to check the accessibility of the pricing URL: %v", err))
			return
		}
		nextFramework.PricingURL = payload.FrameworkConfig.PricingURL
		shouldReloadFrameworkConfig = true
	}
	if payload.FrameworkConfig.PricingSyncInterval != nil {
		syncInterval := int64(*payload.FrameworkConfig.PricingSyncInterval)
		if syncInterval != *nextFramework.PricingSyncInterval {
			nextFramework.PricingSyncInterval = &syncInterval
			shouldReloadFrameworkConfig = true
		}
	}
	if payload.FrameworkConfig.ModelParametersURL != nil {
		effectiveModelParamsURL := *payload.FrameworkConfig.ModelParametersURL
		if effectiveModelParamsURL == "" {
			effectiveModelParamsURL = modelcatalog.DefaultModelParametersURL
		}
		if effectiveModelParamsURL != *nextFramework.ModelParametersURL {
			if effectiveModelParamsURL != modelcatalog.DefaultModelParametersURL {
				if err := checkURLAccessibility(effectiveModelParamsURL); err != nil {
					logger.Warn("failed to check the accessibility of the model parameters URL: %v", err)
					SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("failed to check the accessibility of the model parameters URL: %v", err))
					return
				}
			}
			nextFramework.ModelParametersURL = &effectiveModelParamsURL
			shouldReloadFrameworkConfig = true
		}
	}
	if payload.FrameworkConfig.MCPLibraryURL != nil {
		effectiveMCPLibraryURL := *payload.FrameworkConfig.MCPLibraryURL
		if effectiveMCPLibraryURL == "" {
			effectiveMCPLibraryURL = modelcatalog.DefaultMCPLibraryURL
		}
		if nextFramework.MCPLibraryURL == nil || effectiveMCPLibraryURL != *nextFramework.MCPLibraryURL {
			nextFramework.MCPLibraryURL = &effectiveMCPLibraryURL
			shouldReloadFrameworkConfig = true
		}
	}
	if payload.FrameworkConfig.MCPLibrarySyncInterval != nil {
		syncInterval := *payload.FrameworkConfig.MCPLibrarySyncInterval
		if nextFramework.MCPLibrarySyncInterval == nil || syncInterval != *nextFramework.MCPLibrarySyncInterval {
			nextFramework.MCPLibrarySyncInterval = &syncInterval
			shouldReloadFrameworkConfig = true
		}
	}

	// Validate and prepare AuthConfig up front before any DB or live mutation.
	var preparedAuthConfig *configstore.AuthConfig
	var existingAuthConfig *configstore.AuthConfig
	authChanged := false
	if payload.AuthConfig != nil {
		var err error
		existingAuthConfig, err = h.store.ConfigStore.GetAuthConfig(ctx)
		if err != nil && !errors.Is(err, configstore.ErrNotFound) {
			logger.Warn("failed to get auth config from store: %v", err)
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to get auth config from store: %v", err))
			return
		}
		authCopy := *payload.AuthConfig
		preparedAuthConfig = &authCopy

		passwordRefUnchanged := false
		if existingAuthConfig != nil && preparedAuthConfig.AdminPassword != nil && preparedAuthConfig.AdminPassword.IsFromSecret() &&
			existingAuthConfig.AdminPassword != nil && existingAuthConfig.AdminPassword.IsFromSecret() &&
			preparedAuthConfig.AdminPassword.GetRawRef() == existingAuthConfig.AdminPassword.GetRawRef() &&
			preparedAuthConfig.AdminPassword.GetValue() != "" && existingAuthConfig.AdminPassword.GetValue() != "" {
			if ok, err := encrypt.CompareHash(existingAuthConfig.AdminPassword.GetValue(), preparedAuthConfig.AdminPassword.GetValue()); err == nil && ok {
				passwordRefUnchanged = true
			}
		}

		if existingAuthConfig == nil {
			if preparedAuthConfig.IsEnabled {
				authChanged = true
			}
		} else {
			passwordChanged := preparedAuthConfig.AdminPassword != nil &&
				!preparedAuthConfig.AdminPassword.ShouldPreserveStored() && !passwordRefUnchanged
			usernameChanged := preparedAuthConfig.AdminUserName != nil &&
				!preparedAuthConfig.AdminUserName.Equals(existingAuthConfig.AdminUserName)
			if preparedAuthConfig.IsEnabled != existingAuthConfig.IsEnabled ||
				usernameChanged ||
				passwordChanged {
				authChanged = true
			}
		}

		if preparedAuthConfig.IsEnabled {
			if preparedAuthConfig.AdminUserName == nil {
				preparedAuthConfig.AdminUserName = &schemas.SecretVar{}
			}
			if preparedAuthConfig.AdminPassword == nil {
				preparedAuthConfig.AdminPassword = &schemas.SecretVar{}
			}
			if preparedAuthConfig.AdminUserName.IsFromSecret() && preparedAuthConfig.AdminUserName.GetValue() == "" {
				SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("external reference %s for admin_username resolved to an empty value", preparedAuthConfig.AdminUserName.GetRawRef()))
				return
			}
			if preparedAuthConfig.AdminPassword.IsFromSecret() && preparedAuthConfig.AdminPassword.GetValue() == "" {
				SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("external reference %s for admin_password resolved to an empty value", preparedAuthConfig.AdminPassword.GetRawRef()))
				return
			}
			if existingAuthConfig == nil && (preparedAuthConfig.AdminUserName.GetValue() == "" || preparedAuthConfig.AdminPassword.GetValue() == "") {
				SendError(ctx, fasthttp.StatusBadRequest, "auth username and password must be provided")
				return
			}
			if preparedAuthConfig.AdminUserName.GetValue() != "" {
				if passwordRefUnchanged {
					preparedAuthConfig.AdminPassword = existingAuthConfig.AdminPassword
				} else if preparedAuthConfig.AdminPassword.ShouldPreserveStored() {
					if existingAuthConfig == nil || existingAuthConfig.AdminPassword.GetValue() == "" {
						SendError(ctx, fasthttp.StatusBadRequest, "auth password must be provided")
						return
					}
					preparedAuthConfig.AdminPassword = existingAuthConfig.AdminPassword
				} else {
					passwordPolicyFailures := getPasswordPolicyFailures(preparedAuthConfig.AdminPassword.GetValue())
					if len(passwordPolicyFailures) > 0 {
						SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("auth password must include %s", strings.Join(passwordPolicyFailures, ", ")))
						return
					}
					hashedPassword, err := encrypt.Hash(preparedAuthConfig.AdminPassword.GetValue())
					if err != nil {
						logger.Warn("failed to hash password: %v", err)
						SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to hash password: %v", err))
						return
					}
					if preparedAuthConfig.AdminPassword.IsFromSecret() {
						sv := *preparedAuthConfig.AdminPassword
						sv.Val = hashedPassword
						preparedAuthConfig.AdminPassword = &sv
					} else {
						preparedAuthConfig.AdminPassword = &schemas.SecretVar{Val: hashedPassword}
					}
				}
			}
		} else if existingAuthConfig != nil {
			if preparedAuthConfig.AdminPassword == nil || passwordRefUnchanged || preparedAuthConfig.AdminPassword.ShouldPreserveStored() {
				preparedAuthConfig.AdminPassword = existingAuthConfig.AdminPassword
			}
			if preparedAuthConfig.AdminUserName == nil || preparedAuthConfig.AdminUserName.GetValue() == "" {
				preparedAuthConfig.AdminUserName = existingAuthConfig.AdminUserName
			}
		} else {
			preparedAuthConfig = nil
		}
	}

	var restartReasons []string

	dropExcessChanged := payload.ClientConfig.DropExcessRequests != currentConfig.DropExcessRequests
	if dropExcessChanged {
		updatedConfig.DropExcessRequests = payload.ClientConfig.DropExcessRequests
	}

	shouldReloadMCPToolManagerConfig := false
	if payload.ClientConfig.MCPAgentDepth > 0 && payload.ClientConfig.MCPAgentDepth != currentConfig.MCPAgentDepth {
		updatedConfig.MCPAgentDepth = payload.ClientConfig.MCPAgentDepth
		shouldReloadMCPToolManagerConfig = true
	}
	if payload.ClientConfig.MCPToolExecutionTimeout > 0 && payload.ClientConfig.MCPToolExecutionTimeout != currentConfig.MCPToolExecutionTimeout {
		updatedConfig.MCPToolExecutionTimeout = payload.ClientConfig.MCPToolExecutionTimeout
		shouldReloadMCPToolManagerConfig = true
	}
	if payload.ClientConfig.MCPCodeModeBindingLevel != "" && payload.ClientConfig.MCPCodeModeBindingLevel != currentConfig.MCPCodeModeBindingLevel {
		updatedConfig.MCPCodeModeBindingLevel = payload.ClientConfig.MCPCodeModeBindingLevel
		shouldReloadMCPToolManagerConfig = true
	}
	if payload.ClientConfig.MCPDisableAutoToolInject != currentConfig.MCPDisableAutoToolInject {
		updatedConfig.MCPDisableAutoToolInject = payload.ClientConfig.MCPDisableAutoToolInject
		shouldReloadMCPToolManagerConfig = true
	}
	mcpSyncIntervalChanged := payload.ClientConfig.MCPToolSyncInterval != currentConfig.MCPToolSyncInterval
	if mcpSyncIntervalChanged {
		updatedConfig.MCPToolSyncInterval = payload.ClientConfig.MCPToolSyncInterval
	}
	updatedConfig.MCPEnableTempTokenAuth = payload.ClientConfig.MCPEnableTempTokenAuth

	if !slices.Equal(payload.ClientConfig.PrometheusLabels, currentConfig.PrometheusLabels) {
		updatedConfig.PrometheusLabels = payload.ClientConfig.PrometheusLabels
		restartReasons = append(restartReasons, "Prometheus labels")
	}
	if !slices.Equal(payload.ClientConfig.AllowedOrigins, currentConfig.AllowedOrigins) {
		updatedConfig.AllowedOrigins = payload.ClientConfig.AllowedOrigins
	}
	if !slices.Equal(payload.ClientConfig.AllowedHeaders, currentConfig.AllowedHeaders) {
		updatedConfig.AllowedHeaders = payload.ClientConfig.AllowedHeaders
	}
	if payload.ClientConfig.InitialPoolSize > 0 {
		updatedConfig.InitialPoolSize = payload.ClientConfig.InitialPoolSize
	}
	if payload.ClientConfig.EnableLogging != nil {
		updatedConfig.EnableLogging = payload.ClientConfig.EnableLogging
	}

	updatedConfig.DisableContentLogging = payload.ClientConfig.DisableContentLogging
	updatedConfig.DisableDBPingsInHealth = payload.ClientConfig.DisableDBPingsInHealth
	updatedConfig.DumpErrorsInConsoleLogs = payload.ClientConfig.DumpErrorsInConsoleLogs
	updatedConfig.EnforceAuthOnInference = payload.ClientConfig.EnforceAuthOnInference
	if payload.ClientConfig.MaxRequestBodySizeMB > 0 {
		updatedConfig.MaxRequestBodySizeMB = payload.ClientConfig.MaxRequestBodySizeMB
	}

	newCompat := currentConfig.Compat
	compatChanged := false
	if clientConfigFieldPresent(ctx.PostBody(), "compat") {
		newCompat = payload.ClientConfig.Compat
		compatChanged = newCompat != currentConfig.Compat
		updatedConfig.Compat = newCompat
	}

	if payload.ClientConfig.MCPAgentDepth > 0 {
		updatedConfig.MCPAgentDepth = payload.ClientConfig.MCPAgentDepth
	}
	if payload.ClientConfig.MCPToolExecutionTimeout > 0 {
		updatedConfig.MCPToolExecutionTimeout = payload.ClientConfig.MCPToolExecutionTimeout
	}
	if payload.ClientConfig.MCPToolSyncInterval != currentConfig.MCPToolSyncInterval {
		updatedConfig.MCPToolSyncInterval = payload.ClientConfig.MCPToolSyncInterval
	}
	if payload.ClientConfig.MCPCodeModeBindingLevel != "" {
		updatedConfig.MCPCodeModeBindingLevel = payload.ClientConfig.MCPCodeModeBindingLevel
	}
	if payload.ClientConfig.AsyncJobResultTTL > 0 {
		updatedConfig.AsyncJobResultTTL = payload.ClientConfig.AsyncJobResultTTL
	} else if clientConfigFieldPresent(ctx.PostBody(), "async_job_result_ttl") {
		updatedConfig.AsyncJobResultTTL = logstore.DefaultAsyncJobResultTTL
	}

	updatedConfig.RequiredHeaders = payload.ClientConfig.RequiredHeaders
	updatedConfig.LoggingHeaders = payload.ClientConfig.LoggingHeaders
	updatedConfig.WhitelistedRoutes = payload.ClientConfig.WhitelistedRoutes
	updatedConfig.HideDeletedVirtualKeysInFilters = payload.ClientConfig.HideDeletedVirtualKeysInFilters
	updatedConfig.AllowPerRequestContentStorageOverride = payload.ClientConfig.AllowPerRequestContentStorageOverride
	updatedConfig.AllowPerRequestRawOverride = payload.ClientConfig.AllowPerRequestRawOverride
	updatedConfig.AllowDirectKeys = payload.ClientConfig.AllowDirectKeys
	if payload.ClientConfig.RoutingChainMaxDepth > 0 {
		updatedConfig.RoutingChainMaxDepth = payload.ClientConfig.RoutingChainMaxDepth
	}
	updatedConfig.MCPExternalClientURL = payload.ClientConfig.MCPExternalClientURL
	if payload.ClientConfig.MCPServerAuthMode != "" {
		updatedConfig.MCPServerAuthMode = payload.ClientConfig.MCPServerAuthMode
	}
	if payload.ClientConfig.OAuth2ServerConfig != nil {
		updatedConfig.OAuth2ServerConfig = payload.ClientConfig.OAuth2ServerConfig
	}
	if headerFilterChanged {
		updatedConfig.HeaderFilterConfig = payload.ClientConfig.HeaderFilterConfig
	}
	updatedConfig.LogRetentionDays = payload.ClientConfig.LogRetentionDays

	if errMsg := h.validateUpdateConfigSectionPermissions(ctx, currentConfig, updatedConfig, shouldReloadFrameworkConfig, authChanged, compatChanged, headerFilterChanged, dropExcessChanged, mcpSyncIntervalChanged); errMsg != "" {
		SendError(ctx, fasthttp.StatusForbidden, errMsg)
		return
	}

	// Phase 2: Persist validated configs first before applying live runtime mutations.
	if err := h.store.ConfigStore.UpdateClientConfig(ctx, updatedConfig); err != nil {
		logger.Warn("failed to save configuration: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to save configuration: %v", err))
		return
	}
	if shouldReloadFrameworkConfig {
		if err := h.store.ConfigStore.UpdateFrameworkConfig(ctx, nextFramework); err != nil {
			_ = h.store.ConfigStore.UpdateClientConfig(ctx, currentConfig)
			logger.Warn("failed to save framework configuration: %v", err)
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to save framework configuration: %v", err))
			return
		}
	}
	if preparedAuthConfig != nil && authChanged {
		if err := h.configManager.UpdateAuthConfig(ctx, preparedAuthConfig); err != nil {
			_ = h.store.ConfigStore.UpdateClientConfig(ctx, currentConfig)
			if shouldReloadFrameworkConfig && storedFramework != nil {
				_ = h.store.ConfigStore.UpdateFrameworkConfig(ctx, storedFramework)
			}
			logger.Warn("failed to update auth config: %v", err)
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to update auth config: %v", err))
			return
		}
	}

	// Phase 3: Apply live runtime mutations now that persistence succeeded.
	if h.store.ClientConfig != nil {
		*h.store.ClientConfig = *updatedConfig
	} else {
		h.store.ClientConfig = updatedConfig
	}
	h.store.SyncClientConfigSnapshot()
	if dropExcessChanged {
		h.configManager.UpdateDropExcessRequests(ctx, updatedConfig.DropExcessRequests)
	}
	if mcpSyncIntervalChanged {
		if setter, ok := h.configManager.(interface {
			SetMCPToolSyncInterval(ctx context.Context, interval time.Duration) error
		}); ok && h.store.MCPConfig != nil {
			if err := setter.SetMCPToolSyncInterval(ctx, time.Duration(updatedConfig.MCPToolSyncInterval)*time.Minute); err != nil {
				logger.Warn("failed to apply mcp tool sync interval live: %v", err)
			}
		}
	}
	if shouldReloadMCPToolManagerConfig && h.store.MCPConfig != nil {
		if err := h.configManager.UpdateMCPToolManagerConfig(ctx, updatedConfig.MCPAgentDepth, updatedConfig.MCPToolExecutionTimeout, updatedConfig.MCPCodeModeBindingLevel, updatedConfig.MCPDisableAutoToolInject); err != nil {
			logger.Warn(fmt.Sprintf("failed to update mcp tool manager config: %v", err))
		}
	}
	if h.store.MCPConfig != nil {
		if h.store.MCPConfig.ToolManagerConfig == nil {
			h.store.MCPConfig.ToolManagerConfig = &schemas.MCPToolManagerConfig{}
		}
		h.store.MCPConfig.ToolSyncInterval = time.Duration(updatedConfig.MCPToolSyncInterval) * time.Minute
		h.store.MCPConfig.ToolManagerConfig.MaxAgentDepth = updatedConfig.MCPAgentDepth
		h.store.MCPConfig.ToolManagerConfig.ToolExecutionTimeout = schemas.Duration(time.Duration(updatedConfig.MCPToolExecutionTimeout) * time.Second)
		h.store.MCPConfig.ToolManagerConfig.CodeModeBindingLevel = schemas.CodeModeBindingLevel(updatedConfig.MCPCodeModeBindingLevel)
		h.store.MCPConfig.ToolManagerConfig.DisableAutoToolInject = updatedConfig.MCPDisableAutoToolInject
	}
	if compatChanged {
		newEnabled := newCompat.ConvertTextToChat || newCompat.ConvertChatToResponses || newCompat.ShouldDropParams || newCompat.ShouldConvertParams
		if newEnabled {
			compatCfg := &compat.Config{
				ConvertTextToChat:      newCompat.ConvertTextToChat,
				ConvertChatToResponses: newCompat.ConvertChatToResponses,
				ShouldDropParams:       newCompat.ShouldDropParams,
				ShouldConvertParams:    newCompat.ShouldConvertParams,
			}
			if err := h.configManager.ReloadPlugin(ctx, compat.PluginName, nil, compatCfg, nil, nil); err != nil {
				logger.Warn("failed to load compat plugin: %v", err)
			}
		} else {
			disabledCtx := context.WithValue(ctx, PluginDisabledKey, true)
			if err := h.configManager.RemovePlugin(disabledCtx, compat.PluginName); err != nil {
				logger.Warn("failed to remove compat plugin: %v", err)
			}
		}
	}
	if headerFilterChanged {
		if err := h.configManager.ReloadHeaderFilterConfig(ctx, updatedConfig.HeaderFilterConfig); err != nil {
			logger.Warn("failed to reload header filter config: %v", err)
		}
	}
	if err := h.configManager.ReloadClientConfigFromConfigStore(ctx); err != nil {
		logger.Warn("failed to reload client config from config store: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Configuration saved, but runtime reload failed: %v", err))
		return
	}
	if shouldReloadFrameworkConfig {
		var syncSeconds int64
		if nextFramework.PricingSyncInterval != nil {
			syncSeconds = *nextFramework.PricingSyncInterval
		} else {
			syncSeconds = int64(modelcatalog.DefaultSyncInterval.Seconds())
		}
		h.store.FrameworkConfig = &framework.FrameworkConfig{
			Pricing: &modelcatalog.Config{
				PricingURL:             nextFramework.PricingURL,
				PricingSyncInterval:    &syncSeconds,
				ModelParametersURL:     nextFramework.ModelParametersURL,
				MCPLibraryURL:          nextFramework.MCPLibraryURL,
				MCPLibrarySyncInterval: nextFramework.MCPLibrarySyncInterval,
			},
		}
		if err := h.configManager.UpdateSyncConfig(ctx); err != nil {
			logger.Warn("framework configuration saved but pricing sync reload failed: %v", err)
		}
	}
	if preparedAuthConfig != nil && authChanged {
		if err := h.store.ConfigStore.FlushSessions(ctx); err != nil {
			logger.Warn("updated auth config but failed to flush existing sessions, please restart the server: %v", err)
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("updated auth config but failed to flush existing sessions, please restart the server: %v", err))
			return
		}
		GetAuthCache().FlushSessions()
	}

	// Set restart required flag if any restart-requiring configs changed.
	// Performance tuning (pool size and max request body) is applied live, so a
	// banner left over from an older body-size save is cleared on the next save
	// that does not itself need a restart.
	if len(restartReasons) > 0 {
		reason := fmt.Sprintf("%s settings have been updated. A restart is required for changes to take full effect.", strings.Join(restartReasons, ", "))
		if err := h.store.ConfigStore.SetRestartRequiredConfig(ctx, &configstoreTables.RestartRequiredConfig{
			Required: true,
			Reason:   reason,
		}); err != nil {
			logger.Warn("failed to set restart required config: %v", err)
		}
	} else if existing, err := h.store.ConfigStore.GetRestartRequiredConfig(ctx); err == nil && existing != nil && existing.Required && strings.HasPrefix(existing.Reason, "Max request body size ") {
		if err := h.store.ConfigStore.ClearRestartRequiredConfig(ctx); err != nil {
			logger.Warn("failed to clear restart required config: %v", err)
		}
	}

	ctx.SetStatusCode(fasthttp.StatusOK)
	SendJSON(ctx, map[string]any{
		"status":  "success",
		"message": "configuration updated successfully",
	})
}

// forceSyncPricing triggers an immediate pricing sync and resets the pricing sync timer
func (h *ConfigHandler) forceSyncPricing(ctx *fasthttp.RequestCtx) {
	if h.store.ConfigStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "config store not available")
		return
	}

	if err := h.configManager.ForceReloadPricing(ctx); err != nil {
		logger.Warn("failed to force pricing sync: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to force pricing sync: %v", err))
		return
	}

	ctx.SetStatusCode(fasthttp.StatusOK)
	SendJSON(ctx, map[string]any{
		"status":  "success",
		"message": "pricing synced successfully",
	})
}

// getVectorStoreConfig handles GET /api/vector-store-config.
func (h *ConfigHandler) getVectorStoreConfig(ctx *fasthttp.RequestCtx) {
	cfg, err := h.store.GetVectorStoreConfigRedacted(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to get vector store config: %v", err))
		return
	}
	connected := h.store.VectorStore != nil
	if cfg == nil {
		SendJSON(ctx, map[string]any{
			"enabled":   false,
			"type":      "qdrant",
			"config":    map[string]any{},
			"connected": connected,
		})
		return
	}
	SendJSON(ctx, map[string]any{
		"enabled":   cfg.Enabled,
		"type":      cfg.Type,
		"config":    cfg.Config,
		"connected": connected,
	})
}

func clientConfigFieldPresent(body []byte, field string) bool {
	var raw struct {
		ClientConfig map[string]json.RawMessage `json:"client_config"`
	}
	if err := json.Unmarshal(body, &raw); err != nil {
		return false
	}
	_, ok := raw.ClientConfig[field]
	return ok
}

// updateVectorStoreConfig handles PUT /api/vector-store-config — connect/save like provider keys.
func (h *ConfigHandler) updateVectorStoreConfig(ctx *fasthttp.RequestCtx) {
	var payload vectorstore.Config
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("invalid vector store payload: %v", err))
		return
	}

	var existing *vectorstore.Config
	if h.store.ConfigStore != nil {
		var err error
		existing, err = h.store.ConfigStore.GetVectorStoreConfig(ctx)
		if err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to load existing vector store config: %v", err))
			return
		}
	}
	merged := lib.MergeVectorStoreSecrets(&payload, existing)

	if merged.Enabled {
		switch merged.Type {
		case vectorstore.VectorStoreTypeWeaviate, vectorstore.VectorStoreTypeQdrant, vectorstore.VectorStoreTypePinecone, vectorstore.VectorStoreTypeRedis:
		default:
			SendError(ctx, fasthttp.StatusBadRequest, "vector store type must be weaviate, qdrant, pinecone, or redis")
			return
		}
		if merged.Config == nil {
			SendError(ctx, fasthttp.StatusBadRequest, "vector store config is required when enabled")
			return
		}
	}

	release, warning, err := h.store.ApplyVectorStoreConfig(ctx, merged)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, err.Error())
		return
	}
	defer release()

	// semantic_cache holds the VectorStore from Init: reload it onto the new store, or pause it
	// when no store is connected, before the old store is closed.
	if h.configManager != nil && h.store.ConfigStore != nil {
		_, loadedErr := lib.FindPluginAs[*semanticcache.Plugin](h.store, semanticcache.PluginName)
		pluginLoaded := loadedErr == nil
		if h.store.VectorStore == nil {
			pluginRow, err := h.store.ConfigStore.GetPlugin(ctx, semanticcache.PluginName)
			if err == nil && pluginRow != nil && pluginRow.Enabled {
				if err := h.configManager.ReloadPlugin(ctx, semanticcache.PluginName, pluginRow.Path, pluginRow.Config, pluginRow.Placement, pluginRow.Order); err != nil {
					logger.Warn("failed to move cache onto in-memory store: %v", err)
				}
				if warning == "" {
					warning = "External vector store disconnected. Cache is using process memory until you reconnect."
				}
			} else if pluginLoaded {
				if err := h.configManager.RemovePlugin(ctx, semanticcache.PluginName); err != nil {
					logger.Warn("failed to pause semantic cache after vector store disconnect: %v", err)
				}
			}
		} else {
			pluginRow, err := h.store.ConfigStore.GetPlugin(ctx, semanticcache.PluginName)
			if err == nil && pluginRow != nil && pluginRow.Enabled {
				if err := h.configManager.ReloadPlugin(ctx, semanticcache.PluginName, pluginRow.Path, pluginRow.Config, pluginRow.Placement, pluginRow.Order); err != nil {
					SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("vector store saved but cache plugin reload failed: %v", err))
					return
				}
			}
		}
	}

	redacted := lib.RedactVectorStoreConfig(merged)
	resp := map[string]any{
		"enabled":   redacted.Enabled,
		"type":      redacted.Type,
		"config":    redacted.Config,
		"connected": h.store.VectorStore != nil,
	}
	if warning != "" {
		resp["warning"] = warning
	}
	SendJSON(ctx, resp)
}

// getProxyConfig handles GET /api/proxy-config - Get the current proxy configuration
func (h *ConfigHandler) getProxyConfig(ctx *fasthttp.RequestCtx) {
	if h.store.ConfigStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "config store not available")
		return
	}
	proxyConfig, err := h.store.ConfigStore.GetProxyConfig(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to get proxy config: %v", err))
		return
	}
	if proxyConfig == nil {
		// Return default empty config
		SendJSON(ctx, configstoreTables.GlobalProxyConfig{
			Enabled: false,
			Type:    network.GlobalProxyTypeHTTP,
		})
		return
	}
	// Redact password if present
	if proxyConfig.Password != "" {
		proxyConfig.Password = "<redacted>"
	}
	SendJSON(ctx, proxyConfig)
}

// updateProxyConfig handles PUT /api/proxy-config - Update the proxy configuration
func (h *ConfigHandler) updateProxyConfig(ctx *fasthttp.RequestCtx) {
	if h.store.ConfigStore == nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "config store not initialized")
		return
	}

	var payload configstoreTables.GlobalProxyConfig
	if err := json.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}

	// Validate proxy config
	if payload.Enabled {
		// Validate proxy type
		switch payload.Type {
		case network.GlobalProxyTypeHTTP:
			// HTTP proxy is supported
			// Make sure the URL is provided
			if payload.URL == "" {
				SendError(ctx, fasthttp.StatusBadRequest, "proxy URL is required when proxy is enabled")
				return
			}
			// Validate timeout if provided
			if payload.Timeout < 0 {
				SendError(ctx, fasthttp.StatusBadRequest, "proxy timeout must be non-negative")
				return
			}
		case network.GlobalProxyTypeSOCKS5, network.GlobalProxyTypeTCP:
			SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("proxy type %s is not yet supported", payload.Type))
			return
		default:
			SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("invalid proxy type: %s", payload.Type))
			return
		}

		// Validate URL is provided when enabled
		if payload.URL == "" {
			SendError(ctx, fasthttp.StatusBadRequest, "proxy URL is required when proxy is enabled")
			return
		}

		// Validate timeout if provided
		if payload.Timeout < 0 {
			SendError(ctx, fasthttp.StatusBadRequest, "proxy timeout must be non-negative")
			return
		}
	}

	// Handle password - if it's "<redacted>", keep the existing password
	if payload.Password == "<redacted>" {
		existingConfig, err := h.store.ConfigStore.GetProxyConfig(ctx)
		if err != nil && !errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to get existing proxy config: %v", err))
			return
		}
		if existingConfig != nil {
			payload.Password = existingConfig.Password
		} else {
			payload.Password = ""
		}
	}

	// Save proxy config
	if err := h.store.ConfigStore.UpdateProxyConfig(ctx, &payload); err != nil {
		logger.Warn("failed to save proxy configuration: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to save proxy configuration: %v", err))
		return
	}

	// Pulling the proxy config from the config store
	newProxyConfig, err := h.store.ConfigStore.GetProxyConfig(ctx)
	if err != nil {
		logger.Warn("failed to get proxy config from store: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to get proxy config from store: %v", err))
		return
	}
	if newProxyConfig == nil {
		newProxyConfig = &configstoreTables.GlobalProxyConfig{
			Enabled:       false,
			Type:          network.GlobalProxyTypeHTTP,
			URL:           "",
			Username:      "",
			Password:      "",
			NoProxy:       "",
			Timeout:       0,
			SkipTLSVerify: false,
		}
	}

	// Reload proxy config in the server
	if err := h.configManager.ReloadProxyConfig(ctx, newProxyConfig); err != nil {
		logger.Warn("failed to reload proxy config: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to reload proxy config: %v", err))
		return
	}

	// Set restart required flag for proxy config changes
	if err := h.store.ConfigStore.SetRestartRequiredConfig(ctx, &configstoreTables.RestartRequiredConfig{
		Required: true,
		Reason:   "Proxy configuration has been updated. A restart is required for all changes to take full effect.",
	}); err != nil {
		logger.Warn("failed to set restart required config: %v", err)
	}

	ctx.SetStatusCode(fasthttp.StatusOK)
	SendJSON(ctx, map[string]any{
		"status":  "success",
		"message": "proxy configuration updated successfully",
	})
}

// validateUpdateConfigSectionPermissions ensures callers with section-scoped
// permissions (such as LogsSettings alone) cannot mutate unrelated sections
// through the shared PUT /api/config endpoint.
func (h *ConfigHandler) validateUpdateConfigSectionPermissions(
	ctx *fasthttp.RequestCtx,
	currentConfig *configstore.ClientConfig,
	updatedConfig *configstore.ClientConfig,
	shouldReloadFrameworkConfig bool,
	authChanged bool,
	compatChanged bool,
	headerFilterChanged bool,
	dropExcessChanged bool,
	mcpSyncIntervalChanged bool,
) string {
	store := h.store.ConfigStore
	enableLoggingChanged := (updatedConfig.EnableLogging == nil || *updatedConfig.EnableLogging) !=
		(currentConfig.EnableLogging == nil || *currentConfig.EnableLogging)
	logsChanged := enableLoggingChanged ||
		updatedConfig.DisableContentLogging != currentConfig.DisableContentLogging ||
		updatedConfig.AllowPerRequestContentStorageOverride != currentConfig.AllowPerRequestContentStorageOverride ||
		updatedConfig.AllowPerRequestRawOverride != currentConfig.AllowPerRequestRawOverride ||
		updatedConfig.LogRetentionDays != currentConfig.LogRetentionDays ||
		updatedConfig.HideDeletedVirtualKeysInFilters != currentConfig.HideDeletedVirtualKeysInFilters ||
		!slices.Equal(updatedConfig.LoggingHeaders, currentConfig.LoggingHeaders)
	if logsChanged && !callerHasAnyPermission(ctx, store, [2]string{"LogsSettings", "Update"}, [2]string{"Settings", "Update"}) {
		return "insufficient permissions to update logging settings"
	}

	if !slices.Equal(updatedConfig.PrometheusLabels, currentConfig.PrometheusLabels) &&
		!callerHasAnyPermission(ctx, store, [2]string{"LogsSettings", "Update"}, [2]string{"Observability", "Update"}, [2]string{"Settings", "Update"}) {
		return "insufficient permissions to update observability settings"
	}

	if compatChanged && !callerHasAnyPermission(ctx, store, [2]string{"Compatibility", "Update"}, [2]string{"Settings", "Update"}) {
		return "insufficient permissions to update compatibility settings"
	}

	perfChanged := updatedConfig.InitialPoolSize != currentConfig.InitialPoolSize ||
		updatedConfig.MaxRequestBodySizeMB != currentConfig.MaxRequestBodySizeMB
	if perfChanged && !callerHasAnyPermission(ctx, store, [2]string{"PerformanceTuning", "Update"}, [2]string{"Settings", "Update"}) {
		return "insufficient permissions to update performance tuning settings"
	}

	securityChanged := authChanged ||
		updatedConfig.EnforceAuthOnInference != currentConfig.EnforceAuthOnInference ||
		updatedConfig.AllowDirectKeys != currentConfig.AllowDirectKeys ||
		!slices.Equal(updatedConfig.AllowedOrigins, currentConfig.AllowedOrigins) ||
		!slices.Equal(updatedConfig.AllowedHeaders, currentConfig.AllowedHeaders) ||
		!slices.Equal(updatedConfig.RequiredHeaders, currentConfig.RequiredHeaders) ||
		!slices.Equal(updatedConfig.WhitelistedRoutes, currentConfig.WhitelistedRoutes)
	if securityChanged && !callerHasAnyPermission(ctx, store, [2]string{"Security", "Update"}, [2]string{"Settings", "Update"}) {
		return "insufficient permissions to update security settings"
	}

	clientChanged := dropExcessChanged ||
		updatedConfig.DisableDBPingsInHealth != currentConfig.DisableDBPingsInHealth ||
		updatedConfig.DumpErrorsInConsoleLogs != currentConfig.DumpErrorsInConsoleLogs ||
		updatedConfig.AsyncJobResultTTL != currentConfig.AsyncJobResultTTL ||
		headerFilterChanged
	if clientChanged && !callerHasAnyPermission(ctx, store, [2]string{"ClientSettings", "Update"}, [2]string{"Settings", "Update"}) {
		return "insufficient permissions to update client settings"
	}

	mcpChanged := updatedConfig.MCPAgentDepth != currentConfig.MCPAgentDepth ||
		updatedConfig.MCPToolExecutionTimeout != currentConfig.MCPToolExecutionTimeout ||
		updatedConfig.MCPCodeModeBindingLevel != currentConfig.MCPCodeModeBindingLevel ||
		updatedConfig.MCPDisableAutoToolInject != currentConfig.MCPDisableAutoToolInject ||
		mcpSyncIntervalChanged ||
		updatedConfig.MCPEnableTempTokenAuth != currentConfig.MCPEnableTempTokenAuth ||
		!secretVarsConfigEqual(updatedConfig.MCPExternalClientURL, currentConfig.MCPExternalClientURL) ||
		updatedConfig.MCPServerAuthMode != currentConfig.MCPServerAuthMode ||
		!oauth2ServerConfigEqual(updatedConfig.OAuth2ServerConfig, currentConfig.OAuth2ServerConfig)
	if mcpChanged && !callerHasAnyPermission(ctx, store, [2]string{"MCPSettings", "Update"}, [2]string{"MCPGateway", "Update"}, [2]string{"Settings", "Update"}) {
		return "insufficient permissions to update MCP settings"
	}

	if updatedConfig.RoutingChainMaxDepth != currentConfig.RoutingChainMaxDepth &&
		!callerHasAnyPermission(ctx, store, [2]string{"ModelSettings", "Update"}, [2]string{"PricingOverrides", "Update"}, [2]string{"Settings", "Update"}) {
		return "insufficient permissions to update model settings"
	}

	if shouldReloadFrameworkConfig &&
		!callerHasAnyPermission(ctx, store, [2]string{"ModelSettings", "Update"}, [2]string{"PricingOverrides", "Update"}, [2]string{"MCPSettings", "Update"}, [2]string{"Settings", "Update"}) {
		return "insufficient permissions to update framework settings"
	}

	return ""
}

func secretVarsConfigEqual(a, b *schemas.SecretVar) bool {
	if a.GetRawRef() != b.GetRawRef() {
		return false
	}
	return a.GetValue() == b.GetValue()
}

func oauth2ServerConfigEqual(a, b *configstoreTables.OAuth2ServerConfig) bool {
	if a == nil && b == nil {
		return true
	}
	if a == nil || b == nil {
		return false
	}
	return secretVarsConfigEqual(a.IssuerURL, b.IssuerURL) &&
		a.AuthCodeTTL == b.AuthCodeTTL &&
		a.AccessTokenTTL == b.AccessTokenTTL &&
		a.DisableVKIdentity == b.DisableVKIdentity
}

// headerFilterConfigEqual compares two GlobalHeaderFilterConfig for equality
func headerFilterConfigEqual(a, b *configstoreTables.GlobalHeaderFilterConfig) bool {
	if a == nil && b == nil {
		return true
	}
	if a == nil || b == nil {
		return false
	}
	return slices.Equal(a.Allowlist, b.Allowlist) && slices.Equal(a.Denylist, b.Denylist)
}

// validateHeaderFilterConfig validates that no exact security header names are in the allowlist or denylist
// and that wildcard patterns use valid syntax (only trailing * is supported).
// Wildcard patterns that would match security headers are allowed because security headers
// are unconditionally stripped at runtime regardless of configuration.
// Returns an error if any exact security headers are found or patterns are invalid.
func validateHeaderFilterConfig(config *configstoreTables.GlobalHeaderFilterConfig) error {
	if config == nil {
		return nil
	}

	// Validate pattern syntax and normalize entries (trim, lowercase, drop empties)
	filteredAllow := config.Allowlist[:0]
	for _, header := range config.Allowlist {
		h := strings.ToLower(strings.TrimSpace(header))
		if h == "" {
			continue
		}
		if idx := strings.Index(h, "*"); idx != -1 && idx != len(h)-1 {
			return fmt.Errorf("invalid pattern %q: wildcard (*) is only supported at the end of a pattern", h)
		}
		filteredAllow = append(filteredAllow, h)
	}
	config.Allowlist = filteredAllow
	filteredDeny := config.Denylist[:0]
	for _, header := range config.Denylist {
		h := strings.ToLower(strings.TrimSpace(header))
		if h == "" {
			continue
		}
		if idx := strings.Index(h, "*"); idx != -1 && idx != len(h)-1 {
			return fmt.Errorf("invalid pattern %q: wildcard (*) is only supported at the end of a pattern", h)
		}
		filteredDeny = append(filteredDeny, h)
	}
	config.Denylist = filteredDeny

	var foundSecurityHeaders []string

	// Check allowlist for exact security header names.
	// Wildcard patterns are allowed — security headers are always stripped at runtime
	// unconditionally in ctx.go, regardless of allowlist/denylist configuration.
	for _, header := range config.Allowlist {
		headerLower := strings.ToLower(strings.TrimSpace(header))
		if strings.Contains(headerLower, "*") {
			continue
		}
		if slices.Contains(securityHeaders, headerLower) {
			foundSecurityHeaders = append(foundSecurityHeaders, headerLower)
		}
	}

	// Check denylist for exact security header names.
	for _, header := range config.Denylist {
		headerLower := strings.ToLower(strings.TrimSpace(header))
		if strings.Contains(headerLower, "*") {
			continue
		}
		if slices.Contains(securityHeaders, headerLower) && !slices.Contains(foundSecurityHeaders, headerLower) {
			foundSecurityHeaders = append(foundSecurityHeaders, headerLower)
		}
	}

	if len(foundSecurityHeaders) > 0 {
		return fmt.Errorf("the following headers are not allowed to be configured: %s. These headers are security headers and are always blocked", strings.Join(foundSecurityHeaders, ", "))
	}

	return nil
}

// checkURLAccessibility verifies that the given URL is reachable.
// For file:// URLs it checks that the path exists on disk.
// For http(s):// URLs it performs a GET and expects a 200 OK.
func checkURLAccessibility(rawURL string) error {
	parsed, err := url.Parse(rawURL)
	if err != nil {
		return fmt.Errorf("invalid URL: %w", err)
	}
	if parsed.Scheme == "file" {
		resolved, err := datasheet.ResolveLocalFile(parsed)
		if err != nil {
			return fmt.Errorf("file not accessible: %w", err)
		}
		info, err := os.Stat(resolved)
		if err != nil {
			return fmt.Errorf("file not accessible: %w", err)
		}
		if !info.Mode().IsRegular() {
			return fmt.Errorf("path is not a regular file")
		}
		return nil
	}
	if err := gateway.ValidateExternalURL(rawURL, true); err != nil {
		return fmt.Errorf("URL validation failed: %w", err)
	}
	client := &http.Client{Timeout: 60 * time.Second}
	resp, err := client.Get(rawURL)
	if err != nil {
		return err
	}
	defer func() {
		_, _ = io.Copy(io.Discard, resp.Body)
		resp.Body.Close()
	}()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	return nil
}
