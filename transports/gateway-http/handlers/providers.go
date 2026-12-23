// Package handlers provides HTTP request handlers for the Gateway HTTP transport.
// This file contains all provider management functionality including CRUD operations.
package handlers

import (
	"context"
	"errors"
	"fmt"
	"net/url"
	"slices"
	"sort"
	"strings"
	"time"

	"github.com/bytedance/sonic"
	"github.com/fasthttp/router"
	gateway "github.com/gateway/gateway/core"
	providerUtils "github.com/gateway/gateway/core/providers/utils"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/modelcatalog"
	governanceplugin "github.com/gateway/gateway/plugins/governance"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/valyala/fasthttp"
)

// ModelsManager defines the interface for managing provider models
type ModelsManager interface {
	ReloadProvider(ctx context.Context, provider schemas.ModelProvider) (*tables.TableProvider, error)
	RemoveProvider(ctx context.Context, provider schemas.ModelProvider) error
	GetModelsForProvider(provider schemas.ModelProvider) []string
	GetUnfilteredModelsForProvider(provider schemas.ModelProvider) []string
	UpsertModelPricingAttributes(ctx context.Context, entries []ModelPricingAttributesEntry) error
	OnKeyAdded(ctx context.Context, provider schemas.ModelProvider, key schemas.Key) error
	OnKeyUpdated(ctx context.Context, provider schemas.ModelProvider, key schemas.Key) error
	OnKeyDeleted(ctx context.Context, provider schemas.ModelProvider, keyID string) error
}

// ModelPricingAttributesEntry is the wire shape for PUT /api/models/catalog.
// (model, provider) is the natural key on governance_model_pricing.
type ModelPricingAttributesEntry struct {
	Model                string            `json:"model"`
	Provider             string            `json:"provider"`
	AdditionalAttributes map[string]string `json:"additional_attributes,omitempty"`
}

// ProviderHandler manages HTTP requests for provider operations
type ProviderHandler struct {
	dbStore       configstore.ConfigStore
	inMemoryStore *lib.Config
	client        *gateway.Gateway
	modelsManager ModelsManager
}

// NewProviderHandler creates a new provider handler instance
func NewProviderHandler(modelsManager ModelsManager, inMemoryStore *lib.Config, client *gateway.Gateway) *ProviderHandler {
	return &ProviderHandler{
		dbStore:       inMemoryStore.ConfigStore,
		inMemoryStore: inMemoryStore,
		client:        client,
		modelsManager: modelsManager,
	}
}

type ProviderStatus = string

const (
	ProviderStatusActive  ProviderStatus = "active"  // Provider is active and working
	ProviderStatusError   ProviderStatus = "error"   // Provider failed to initialize
	ProviderStatusDeleted ProviderStatus = "deleted" // Provider is deleted from the store
)

// ProviderResponse represents the response for provider operations
type ProviderResponse struct {
	Name                     schemas.ModelProvider            `json:"name"`
	NetworkConfig            schemas.NetworkConfig            `json:"network_config"`                   // Network-related settings
	ConcurrencyAndBufferSize schemas.ConcurrencyAndBufferSize `json:"concurrency_and_buffer_size"`      // Concurrency settings
	ProxyConfig              *schemas.ProxyConfig             `json:"proxy_config"`                     // Proxy configuration
	SendBackRawRequest       bool                             `json:"send_back_raw_request"`            // Include raw request in GatewayResponse
	SendBackRawResponse      bool                             `json:"send_back_raw_response"`           // Include raw response in GatewayResponse
	StoreRawRequestResponse  bool                             `json:"store_raw_request_response"`       // Capture raw request/response for internal logging only
	CustomProviderConfig     *schemas.CustomProviderConfig    `json:"custom_provider_config,omitempty"` // Custom provider configuration
	OpenAIConfig             *schemas.OpenAIConfig            `json:"openai_config,omitempty"`          // OpenAI-specific configuration
	ProviderStatus           ProviderStatus                   `json:"provider_status"`                  // Health/initialization status of the provider
	Status                   string                           `json:"status,omitempty"`                 // Operational status (e.g., list_models_failed)
	Description              string                           `json:"description,omitempty"`            // Error/status description
	ConfigHash               string                           `json:"config_hash,omitempty"`            // Hash of config.json version, used for change detection
}

// ListProvidersResponse represents the response for listing all providers
type ListProvidersResponse struct {
	Providers []ProviderResponse `json:"providers"`
	Total     int                `json:"total"`
}

// ErrorResponse represents an error response
type ErrorResponse struct {
	Error   string `json:"error"`
	Message string `json:"message,omitempty"`
}

type providerCreatePayload struct {
	Provider                 schemas.ModelProvider             `json:"provider"`
	NetworkConfig            *schemas.NetworkConfig            `json:"network_config,omitempty"`
	ConcurrencyAndBufferSize *schemas.ConcurrencyAndBufferSize `json:"concurrency_and_buffer_size,omitempty"`
	ProxyConfig              *schemas.ProxyConfig              `json:"proxy_config,omitempty"`
	SendBackRawRequest       *bool                             `json:"send_back_raw_request,omitempty"`
	SendBackRawResponse      *bool                             `json:"send_back_raw_response,omitempty"`
	StoreRawRequestResponse  *bool                             `json:"store_raw_request_response,omitempty"`
	CustomProviderConfig     *schemas.CustomProviderConfig     `json:"custom_provider_config,omitempty"`
	OpenAIConfig             *schemas.OpenAIConfig             `json:"openai_config,omitempty"` // OpenAI-specific configuration
}

type providerUpdatePayload struct {
	NetworkConfig            schemas.NetworkConfig            `json:"network_config"`
	ConcurrencyAndBufferSize schemas.ConcurrencyAndBufferSize `json:"concurrency_and_buffer_size"`
	ProxyConfig              *schemas.ProxyConfig             `json:"proxy_config,omitempty"`
	SendBackRawRequest       *bool                            `json:"send_back_raw_request,omitempty"`
	SendBackRawResponse      *bool                            `json:"send_back_raw_response,omitempty"`
	StoreRawRequestResponse  *bool                            `json:"store_raw_request_response,omitempty"`
	CustomProviderConfig     *schemas.CustomProviderConfig    `json:"custom_provider_config,omitempty"`
	OpenAIConfig             *schemas.OpenAIConfig            `json:"openai_config,omitempty"` // OpenAI-specific configuration
}

// liveProviderStatus reports the provider status the same way listProviders and
// getProvider do: a provider is "active" only when the gateway client actually has
// it loaded (e.g. a provider with no usable key is not). Mutating endpoints used to
// hard-code "active", which disagreed with the very next GET.
func (h *ProviderHandler) liveProviderStatus(provider schemas.ModelProvider) ProviderStatus {
	if h.client == nil {
		return ProviderStatusError
	}
	loaded, err := h.client.GetConfiguredProviders()
	if err != nil || !slices.Contains(loaded, provider) {
		return ProviderStatusError
	}
	return ProviderStatusActive
}

// RegisterRoutes registers all provider management routes
func (h *ProviderHandler) RegisterRoutes(r *router.Router, middlewares ...schemas.GatewayHTTPMiddleware) {
	// Provider CRUD operations
	r.GET("/api/providers", lib.ChainMiddlewares(h.listProviders, middlewares...))
	r.GET("/api/providers/{provider}", lib.ChainMiddlewares(h.getProvider, middlewares...))
	r.GET("/api/providers/{provider}/keys", lib.ChainMiddlewares(h.listProviderKeys, middlewares...))
	r.GET("/api/providers/{provider}/keys/{key_id}", lib.ChainMiddlewares(h.getProviderKey, middlewares...))
	r.POST("/api/providers", lib.ChainMiddlewares(h.addProvider, middlewares...))
	r.POST("/api/providers/{provider}/keys", lib.ChainMiddlewares(h.createProviderKey, middlewares...))
	r.PUT("/api/providers/{provider}", lib.ChainMiddlewares(h.updateProvider, middlewares...))
	r.PUT("/api/providers/{provider}/keys/{key_id}", lib.ChainMiddlewares(h.updateProviderKey, middlewares...))
	r.POST("/api/providers/{provider}/keys/{key_id}/discover", lib.ChainMiddlewares(h.rediscoverProviderKey, middlewares...))
	r.DELETE("/api/providers/{provider}", lib.ChainMiddlewares(h.deleteProvider, middlewares...))
	r.DELETE("/api/providers/{provider}/keys/{key_id}", lib.ChainMiddlewares(h.deleteProviderKey, middlewares...))
	r.GET("/api/keys", lib.ChainMiddlewares(h.listKeys, middlewares...))
	r.GET("/api/models", lib.ChainMiddlewares(h.listModels, middlewares...))
	r.GET("/api/models/details", lib.ChainMiddlewares(h.listModelDetails, middlewares...))
	r.GET("/api/models/parameters", lib.ChainMiddlewares(h.getModelParameters, middlewares...))
	r.GET("/api/models/base", lib.ChainMiddlewares(h.listBaseModels, middlewares...))
	r.PUT("/api/models/catalog", lib.ChainMiddlewares(h.upsertModelCatalogEntries, middlewares...))
}

// listProviders handles GET /api/providers - List all providers
func (h *ProviderHandler) listProviders(ctx *fasthttp.RequestCtx) {
	// Fetching providers from database or in-memory store
	var providers map[schemas.ModelProvider]configstore.ProviderConfig
	if h.dbStore != nil {
		var err error
		providers, err = h.dbStore.GetProvidersConfig(ctx)
		if err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to get providers: %v", err))
			return
		}
	} else {
		h.inMemoryStore.Mu.RLock()
		providers = h.inMemoryStore.Providers
		h.inMemoryStore.Mu.RUnlock()
	}
	providersInClient, err := h.client.GetConfiguredProviders()
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to get providers from client: %v", err))
		return
	}
	providerResponses := []ProviderResponse{}

	for providerName, provider := range providers {
		config := provider.Redacted()

		providerStatus := ProviderStatusError
		if slices.Contains(providersInClient, providerName) {
			providerStatus = ProviderStatusActive
		}
		providerResponses = append(providerResponses, h.getProviderResponseFromConfig(providerName, *config, providerStatus))
	}
	// Sort providers alphabetically
	sort.Slice(providerResponses, func(i, j int) bool {
		return providerResponses[i].Name < providerResponses[j].Name
	})
	response := ListProvidersResponse{
		Providers: providerResponses,
		Total:     len(providerResponses),
	}

	SendJSON(ctx, response)
}

// getProvider handles GET /api/providers/{provider} - Get specific provider
func (h *ProviderHandler) getProvider(ctx *fasthttp.RequestCtx) {
	provider, err := getProviderFromCtx(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("Invalid provider: %v", err))
		return
	}

	providersInClient, err := h.client.GetConfiguredProviders()
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to get providers from client: %v", err))
		return
	}

	var config *configstore.ProviderConfig
	if h.dbStore != nil {
		config, err = h.dbStore.GetProviderConfig(ctx, provider)
		if err != nil {
			if errors.Is(err, configstore.ErrNotFound) {
				SendError(ctx, fasthttp.StatusNotFound, fmt.Sprintf("Provider not found: %v", err))
				return
			}
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to get provider config: %v", err))
			return
		}
	} else {
		config, err = h.inMemoryStore.GetProviderConfigRaw(provider)
		if err != nil {
			if errors.Is(err, lib.ErrNotFound) {
				SendError(ctx, fasthttp.StatusNotFound, fmt.Sprintf("Provider not found: %v", err))
				return
			}
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to get provider config: %v", err))
			return
		}
	}
	redactedConfig := config.Redacted()

	providerStatus := ProviderStatusError
	if slices.Contains(providersInClient, provider) {
		providerStatus = ProviderStatusActive
	}

	response := h.getProviderResponseFromConfig(provider, *redactedConfig, providerStatus)

	SendJSON(ctx, response)
}

// addProvider handles POST /api/providers - Add a new provider
// NOTE: This only gets called when a new custom provider is added
func (h *ProviderHandler) addProvider(ctx *fasthttp.RequestCtx) {
	var payload providerCreatePayload
	if err := sonic.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	// Validate provider
	payload.Provider = schemas.ModelProvider(strings.TrimSpace(string(payload.Provider)))
	if payload.Provider == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Missing provider")
		return
	}
	if strings.ContainsAny(string(payload.Provider), "/?#\\") {
		SendError(ctx, fasthttp.StatusBadRequest, "Provider name cannot contain '/', '?', '#', or '\\'")
		return
	}
	if payload.CustomProviderConfig != nil {
		// custom provider key should not be same as standard provider names (case-insensitive)
		if gateway.IsStandardProvider(payload.Provider) || gateway.IsStandardProvider(schemas.ModelProvider(strings.ToLower(string(payload.Provider)))) {
			SendError(ctx, fasthttp.StatusBadRequest, "Custom provider cannot be same as a standard provider")
			return
		}
		if payload.CustomProviderConfig.BaseProviderType == "" {
			SendError(ctx, fasthttp.StatusBadRequest, "BaseProviderType is required when CustomProviderConfig is provided")
			return
		}
		// check if base provider is a supported base provider
		if !gateway.IsSupportedBaseProvider(payload.CustomProviderConfig.BaseProviderType) {
			SendError(ctx, fasthttp.StatusBadRequest, "BaseProviderType must be a standard provider")
			return
		}
	}
	if payload.ConcurrencyAndBufferSize != nil {
		if payload.ConcurrencyAndBufferSize.Concurrency == 0 {
			SendError(ctx, fasthttp.StatusBadRequest, "Concurrency must be greater than 0")
			return
		}
		if payload.ConcurrencyAndBufferSize.BufferSize == 0 {
			SendError(ctx, fasthttp.StatusBadRequest, "Buffer size must be greater than 0")
			return
		}
		if payload.ConcurrencyAndBufferSize.Concurrency > payload.ConcurrencyAndBufferSize.BufferSize {
			SendError(ctx, fasthttp.StatusBadRequest, "Concurrency must be less than or equal to buffer size")
			return
		}
	}
	// Validate retry backoff values if NetworkConfig is provided
	if payload.NetworkConfig != nil {
		if err := validateRetryBackoff(payload.NetworkConfig); err != nil {
			SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("Invalid retry backoff: %v", err))
			return
		}
		if payload.NetworkConfig.BaseURL != "" {
			// Normalize before validate so scheme-less / trailing-/v1 pastes are accepted.
			payload.NetworkConfig.BaseURL = normalizeProviderBaseURL(payload.NetworkConfig.BaseURL, payload.CustomProviderConfig)
			applyVersionedOpenAIPathOverrides(payload.NetworkConfig.BaseURL, payload.CustomProviderConfig)
			if err := gateway.ValidateExternalURL(payload.NetworkConfig.BaseURL, payload.NetworkConfig.AllowPrivateNetwork); err != nil {
				SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("Invalid base URL: %v", err))
				return
			}
		}
	}
	// Check if provider already exists
	if _, err := h.inMemoryStore.GetProviderConfigRedacted(payload.Provider); err != nil {
		if !errors.Is(err, lib.ErrNotFound) {
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to check provider config: %v", err))
			return
		}
	} else {
		SendError(ctx, fasthttp.StatusConflict, fmt.Sprintf("Provider %s already exists", payload.Provider))
		return
	}

	// Construct ProviderConfig from individual fields
	config := configstore.ProviderConfig{
		NetworkConfig:            payload.NetworkConfig,
		ProxyConfig:              payload.ProxyConfig,
		ConcurrencyAndBufferSize: payload.ConcurrencyAndBufferSize,
		SendBackRawRequest:       payload.SendBackRawRequest != nil && *payload.SendBackRawRequest,
		SendBackRawResponse:      payload.SendBackRawResponse != nil && *payload.SendBackRawResponse,
		StoreRawRequestResponse:  payload.StoreRawRequestResponse != nil && *payload.StoreRawRequestResponse,
		CustomProviderConfig:     payload.CustomProviderConfig,
		OpenAIConfig:             payload.OpenAIConfig,
	}
	// Validate custom provider configuration before persisting
	if err := lib.ValidateCustomProvider(config, payload.Provider); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("Invalid custom provider config: %v", err))
		return
	}
	// Add provider to store (env vars will be processed by store)
	if err := h.inMemoryStore.AddProvider(ctx, payload.Provider, config); err != nil {
		logger.Warn("Failed to add provider %s: %v", payload.Provider, err)
		if errors.Is(err, lib.ErrAlreadyExists) {
			SendError(ctx, fasthttp.StatusConflict, err.Error())
			return
		}
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to add provider: %v", err))
		return
	}
	logger.Info("Provider %s added successfully", payload.Provider)

	if err := h.reloadProviderAfterCreate(ctx, payload.Provider); err != nil {
		logger.Warn("Failed to reload provider %s after add: %v", payload.Provider, err)
		if rollbackErr := h.inMemoryStore.RemoveProvider(context.Background(), payload.Provider); rollbackErr != nil {
			logger.Error("Failed to rollback provider %s after reload failure: %v", payload.Provider, rollbackErr)
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to initialize provider after add: %v (rollback failed: %v)", err, rollbackErr))
			return
		}
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to initialize provider after add: %v", err))
		return
	}
	h.reloadAdaptiveRoutingKeys(ctx)

	// Get redacted config for response (in-memory store is now updated by updateKeyStatus)
	redactedConfig, err := h.inMemoryStore.GetProviderConfigRedacted(payload.Provider)
	if err != nil {
		logger.Warn("Failed to get redacted config for provider %s: %v", payload.Provider, err)
		// Fall back to the raw config (no keys)
		response := h.getProviderResponseFromConfig(payload.Provider, configstore.ProviderConfig{
			NetworkConfig:            config.NetworkConfig,
			ConcurrencyAndBufferSize: config.ConcurrencyAndBufferSize,
			ProxyConfig:              config.ProxyConfig,
			SendBackRawRequest:       config.SendBackRawRequest,
			SendBackRawResponse:      config.SendBackRawResponse,
			StoreRawRequestResponse:  config.StoreRawRequestResponse,
			CustomProviderConfig:     config.CustomProviderConfig,
			Status:                   config.Status,
			Description:              config.Description,
		}, h.liveProviderStatus(payload.Provider))
		SendJSON(ctx, response)
		return
	}

	response := h.getProviderResponseFromConfig(payload.Provider, *redactedConfig, h.liveProviderStatus(payload.Provider))

	SendJSON(ctx, response)
}

// updateProvider handles PUT /api/providers/{provider} - Update provider config
// NOTE: This endpoint expects ALL fields to be provided in the request body,
// including both edited and non-edited fields. Partial updates are not supported.
// The frontend should send the complete provider configuration.
// This flow upserts the config
func (h *ProviderHandler) updateProvider(ctx *fasthttp.RequestCtx) {
	provider, err := getProviderFromCtx(ctx)
	if err != nil {
		// If not found, then first we create and then update
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("Invalid provider: %v", err))
		return
	}

	var payload = struct {
		Keys []schemas.Key `json:"keys"` // API keys for the provider
		providerUpdatePayload
	}{}

	if err := sonic.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}

	// Reject `keys` in the request body. This endpoint manages provider-level
	// configuration only; keys are managed via the dedicated /keys endpoints
	// (POST/PUT/DELETE /api/providers/{provider}/keys[/{key_id}]). Accepting
	// the field silently would discard the caller's intent — the construction
	// below ignores `payload.Keys` and reuses `oldConfigRaw.Keys`. Failing
	// fast keeps the API contract honest.
	if len(payload.Keys) > 0 {
		SendError(
			ctx,
			fasthttp.StatusBadRequest,
			"keys are not accepted on this endpoint; use POST/PUT /api/providers/{provider}/keys[/{key_id}] to manage keys",
		)
		return
	}

	// Get the raw config to access actual values for merging with redacted request values
	oldConfigRaw, err := h.inMemoryStore.GetProviderConfigRaw(provider)
	if err != nil {
		if !errors.Is(err, lib.ErrNotFound) {
			logger.Warn("Failed to get old config for provider %s: %v", provider, err)
			SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
			return
		}
	}

	if oldConfigRaw == nil {
		oldConfigRaw = &configstore.ProviderConfig{}
	}

	oldRedactedConfig, err := h.inMemoryStore.GetProviderConfigRedacted(provider)
	if err != nil {
		if !errors.Is(err, lib.ErrNotFound) {
			logger.Warn("Failed to get old redacted config for provider %s: %v", provider, err)
			SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
			return
		}
	}

	if oldRedactedConfig == nil {
		oldRedactedConfig = &configstore.ProviderConfig{}
	}

	// Construct ProviderConfig from individual fields (keys are managed separately via /keys endpoints)
	config := configstore.ProviderConfig{
		Keys:                     oldConfigRaw.Keys,
		NetworkConfig:            oldConfigRaw.NetworkConfig,
		ConcurrencyAndBufferSize: oldConfigRaw.ConcurrencyAndBufferSize,
		ProxyConfig:              oldConfigRaw.ProxyConfig,
		CustomProviderConfig:     oldConfigRaw.CustomProviderConfig,
		OpenAIConfig:             oldConfigRaw.OpenAIConfig,
		StoreRawRequestResponse:  oldConfigRaw.StoreRawRequestResponse,
		Status:                   oldConfigRaw.Status,
		Description:              oldConfigRaw.Description,
	}

	if payload.ConcurrencyAndBufferSize.Concurrency == 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "Concurrency must be greater than 0")
		return
	}
	if payload.ConcurrencyAndBufferSize.BufferSize == 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "Buffer size must be greater than 0")
		return
	}

	if payload.ConcurrencyAndBufferSize.Concurrency > payload.ConcurrencyAndBufferSize.BufferSize {
		SendError(ctx, fasthttp.StatusBadRequest, "Concurrency must be less than or equal to buffer size")
		return
	}

	// Build a prospective config with the requested CustomProviderConfig (including nil)
	prospective := config
	prospective.CustomProviderConfig = payload.CustomProviderConfig
	if err := lib.ValidateCustomProviderUpdate(prospective, *oldConfigRaw, provider); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("Invalid custom provider config: %v", err))
		return
	}

	nc := payload.NetworkConfig

	// Validate retry backoff values
	if err := validateRetryBackoff(&nc); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("Invalid retry backoff: %v", err))
		return
	}
	if nc.BaseURL != "" {
		// Normalize before validate so scheme-less / trailing-/v1 pastes are accepted.
		nc.BaseURL = normalizeProviderBaseURL(nc.BaseURL, payload.CustomProviderConfig)
		applyVersionedOpenAIPathOverrides(nc.BaseURL, payload.CustomProviderConfig)
		if err := gateway.ValidateExternalURL(nc.BaseURL, nc.AllowPrivateNetwork); err != nil {
			SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("Invalid base URL: %v", err))
			return
		}
	}

	config.ConcurrencyAndBufferSize = &payload.ConcurrencyAndBufferSize
	// Merge network config - restore ca_cert_pem if the redacted placeholder was sent back
	if oldConfigRaw.NetworkConfig != nil && oldRedactedConfig.NetworkConfig != nil && nc.CACertPEM != nil {
		if nc.CACertPEM.IsRedacted() && nc.CACertPEM.Equals(oldRedactedConfig.NetworkConfig.CACertPEM) {
			nc.CACertPEM = oldConfigRaw.NetworkConfig.CACertPEM
		}
	}
	config.NetworkConfig = &nc
	// Merge proxy config - preserve secrets if redacted values were sent back
	if payload.ProxyConfig != nil && oldConfigRaw.ProxyConfig != nil && oldRedactedConfig.ProxyConfig != nil {
		if payload.ProxyConfig.URL != nil && payload.ProxyConfig.URL.IsRedacted() && payload.ProxyConfig.URL.Equals(oldRedactedConfig.ProxyConfig.URL) {
			payload.ProxyConfig.URL = oldConfigRaw.ProxyConfig.URL
		}
		if payload.ProxyConfig.Username != nil && payload.ProxyConfig.Username.IsRedacted() && payload.ProxyConfig.Username.Equals(oldRedactedConfig.ProxyConfig.Username) {
			payload.ProxyConfig.Username = oldConfigRaw.ProxyConfig.Username
		}
		if payload.ProxyConfig.Password != nil && payload.ProxyConfig.Password.IsRedacted() && payload.ProxyConfig.Password.Equals(oldRedactedConfig.ProxyConfig.Password) {
			payload.ProxyConfig.Password = oldConfigRaw.ProxyConfig.Password
		}
		if payload.ProxyConfig.CACertPEM != nil && payload.ProxyConfig.CACertPEM.IsRedacted() && payload.ProxyConfig.CACertPEM.Equals(oldRedactedConfig.ProxyConfig.CACertPEM) {
			payload.ProxyConfig.CACertPEM = oldConfigRaw.ProxyConfig.CACertPEM
		}
	}

	config.ProxyConfig = payload.ProxyConfig
	config.CustomProviderConfig = payload.CustomProviderConfig
	config.OpenAIConfig = payload.OpenAIConfig
	if payload.SendBackRawRequest != nil {
		config.SendBackRawRequest = *payload.SendBackRawRequest
	}
	if payload.SendBackRawResponse != nil {
		config.SendBackRawResponse = *payload.SendBackRawResponse
	}
	if payload.StoreRawRequestResponse != nil {
		config.StoreRawRequestResponse = *payload.StoreRawRequestResponse
	}

	// Add provider to store if it doesn't exist (upsert behavior)
	if _, err := h.inMemoryStore.GetProviderConfigRaw(provider); err != nil {
		if !errors.Is(err, lib.ErrNotFound) {
			logger.Warn("Failed to get provider %s: %v", provider, err)
			SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to get provider: %v", err))
			return
		}
		// Adding the provider to store
		if err := h.inMemoryStore.AddProvider(ctx, provider, config); err != nil {
			// In an upsert flow, "already exists" is not fatal — the provider may have been
			// added concurrently or exist in the DB from a previous failed attempt.
			if !errors.Is(err, lib.ErrAlreadyExists) {
				logger.Warn("Failed to add provider %s: %v", provider, err)
				SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to add provider: %v", err))
				return
			}
			logger.Info("Provider %s already exists during upsert, proceeding with update", provider)
		}
	}

	// Update provider config in store (env vars will be processed by store)
	if err := h.inMemoryStore.UpdateProviderConfig(ctx, provider, config); err != nil {
		logger.Warn("Failed to update provider %s: %v", provider, err)
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to update provider: %v", err))
		return
	}
	// Attempt model discovery (also triggers cluster broadcast via ReloadProvider).
	// For keyless providers, model discovery is skipped but we still need to
	// call ReloadProvider directly so the config change is broadcast to cluster peers.
	if payload.CustomProviderConfig != nil && payload.CustomProviderConfig.IsKeyLess {
		ctxWithTimeout, cancel := context.WithTimeout(context.Background(), 15*time.Second)
		defer cancel()
		if _, reloadErr := h.modelsManager.ReloadProvider(ctxWithTimeout, provider); reloadErr != nil {
			logger.Warn("ReloadProvider failed for keyless provider %s: %v", provider, reloadErr)
		}
	} else {
		err = h.attemptModelDiscovery(ctx, provider, payload.CustomProviderConfig)
		if err != nil {
			logger.Warn("Model discovery failed for provider %s: %v", provider, err)
		}
	}

	// Get redacted config for response (in-memory store is now updated by updateKeyStatus)
	redactedConfig, err := h.inMemoryStore.GetProviderConfigRedacted(provider)
	if err != nil {
		logger.Warn("Failed to get redacted config for provider %s: %v", provider, err)
		// Fall back to sanitized config (no keys)
		response := h.getProviderResponseFromConfig(provider, configstore.ProviderConfig{
			NetworkConfig:            config.NetworkConfig,
			ConcurrencyAndBufferSize: config.ConcurrencyAndBufferSize,
			ProxyConfig:              config.ProxyConfig,
			SendBackRawRequest:       config.SendBackRawRequest,
			SendBackRawResponse:      config.SendBackRawResponse,
			StoreRawRequestResponse:  config.StoreRawRequestResponse,
			CustomProviderConfig:     config.CustomProviderConfig,
			Status:                   config.Status,
			Description:              config.Description,
		}, h.liveProviderStatus(provider))
		SendJSON(ctx, response)
		return
	}

	response := h.getProviderResponseFromConfig(provider, *redactedConfig, h.liveProviderStatus(provider))

	SendJSON(ctx, response)
}

// deleteProvider handles DELETE /api/providers/{provider} - Remove provider
func (h *ProviderHandler) deleteProvider(ctx *fasthttp.RequestCtx) {
	provider, err := getProviderFromCtx(ctx)
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("Invalid provider: %v", err))
		return
	}

	// Check if provider exists
	if _, err := h.inMemoryStore.GetProviderConfigRedacted(provider); err != nil {
		if errors.Is(err, lib.ErrNotFound) {
			SendError(ctx, fasthttp.StatusNotFound, fmt.Sprintf("Provider %s not found", provider))
			return
		}
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("Failed to get provider: %v", err))
		return
	}

	if err := h.modelsManager.RemoveProvider(ctx, provider); err != nil {
		logger.Warn("Failed to delete provider %s: %v", provider, err)
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to delete provider: %v", err))
		return
	}

	h.reloadAdaptiveRoutingKeys(ctx)

	response := ProviderResponse{
		Name: provider,
	}

	SendJSON(ctx, response)
}

// listKeys handles GET /api/keys - List all keys
func (h *ProviderHandler) listKeys(ctx *fasthttp.RequestCtx) {
	// Prompt Repository is VK-only; provider key metadata is not for plain members.
	if !memberMayReadProviderKeys(ctx, h.dbStore) {
		SendError(ctx, fasthttp.StatusForbidden, "Forbidden: provider keys are not available to this account")
		return
	}
	keys, err := h.inMemoryStore.GetAllKeys()
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to get keys: %v", err))
		return
	}

	SendJSON(ctx, keys)
}

// ModelResponse represents a single model in the response
type ModelResponse struct {
	Name             string   `json:"name"`
	Provider         string   `json:"provider"`
	IsDeprecated     bool     `json:"is_deprecated,omitempty"`
	AccessibleByKeys []string `json:"accessible_by_keys,omitempty"`
}

// ListModelsResponse represents the response for listing models
type ListModelsResponse struct {
	Models []ModelResponse `json:"models"`
	Total  int             `json:"total"`
}

// ModelDetailsResponse represents a model with capability metadata.
type ModelDetailsResponse struct {
	Name                 string                `json:"name"`
	Provider             string                `json:"provider"`
	ContextLength        *int                  `json:"context_length,omitempty"`
	MaxInputTokens       *int                  `json:"max_input_tokens,omitempty"`
	MaxOutputTokens      *int                  `json:"max_output_tokens,omitempty"`
	Architecture         *schemas.Architecture `json:"architecture,omitempty"`
	IsDeprecated         bool                  `json:"is_deprecated,omitempty"`
	AdditionalAttributes map[string]string     `json:"additional_attributes,omitempty"`
	AccessibleByKeys     []string              `json:"accessible_by_keys,omitempty"`
}

// ListModelDetailsResponse represents the response for listing detailed models.
type ListModelDetailsResponse struct {
	Models []ModelDetailsResponse `json:"models"`
	Total  int                    `json:"total"`
}

type modelListQuery struct {
	Provider   schemas.ModelProvider
	Providers  []schemas.ModelProvider
	Query      string
	KeyIDs     []string
	Limit      int
	Offset     int
	Unfiltered bool
	// VK-based filtering: populated when a virtual key is found in request headers.
	// HasVKFilter=true restricts providers/models to those allowed by the VK.
	HasVKFilter       bool
	VKProviderConfigs []tables.TableVirtualKeyProviderConfig
}

type listedModel struct {
	Name             string
	Provider         schemas.ModelProvider
	AccessibleByKeys []string
}

// listModels handles GET /api/models - List models with filtering
// Query parameters:
//   - query: Filter models by name (case-insensitive partial match)
//   - provider: Filter by specific provider name
//   - keys: Comma-separated list of provider key UUIDs to filter models accessible by those keys
//   - vks: Comma-separated virtual key IDs to scope providers/models (UI ModelMultiselect)
//   - unfiltered: If true, expand model pool (still respects keys/vks filters)
//   - limit: Maximum number of results to return (default: 1000)
//
// Request headers:
//   - x-uf-vk / Authorization: Bearer / x-api-key / x-goog-api-key: Virtual key (sk-uf-…) to scope
//     results to providers and models allowed by that virtual key.
func (h *ProviderHandler) listModels(ctx *fasthttp.RequestCtx) {
	query, ok := h.parseModelListQuery(ctx, 1000)
	if !ok {
		return
	}
	allModels, total, err := h.listManagementModels(query)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to get providers: %v", err))
		return
	}

	responseModels := make([]ModelResponse, 0, len(allModels))
	for _, model := range allModels {
		entry := ModelResponse{
			Name:         model.Name,
			Provider:     string(model.Provider),
			IsDeprecated: h.isModelDeprecated(model.Name, model.Provider),
		}
		if len(model.AccessibleByKeys) > 0 {
			entry.AccessibleByKeys = model.AccessibleByKeys
		}
		responseModels = append(responseModels, entry)
	}

	response := ListModelsResponse{
		Models: responseModels,
		Total:  total,
	}

	SendJSON(ctx, response)
}

// listModelDetails handles GET /api/models/details - List models with capability metadata.
// Query parameters:
//   - query: Filter models by name (case-insensitive partial match)
//   - provider: Filter by specific provider name
//   - keys: Comma-separated list of key IDs to filter models accessible by those keys
//   - unfiltered: If true, bypass provider-level model pool restrictions only
//   - limit: Maximum number of results to return (default: 1000)
//   - offset: Number of results to skip (for pagination)
//
// Request headers:
//   - x-uf-vk / Authorization: Bearer / x-api-key / x-goog-api-key: Virtual key (sk-uf-…) to scope
//     results to providers and models allowed by that virtual key.
func (h *ProviderHandler) listModelDetails(ctx *fasthttp.RequestCtx) {
	query, ok := h.parseModelListQuery(ctx, 1000)
	if !ok {
		return
	}

	modelCatalog := h.inMemoryStore.ModelCatalog
	allModels, total, err := h.listManagementModels(query)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to get providers: %v", err))
		return
	}

	responseModels := make([]ModelDetailsResponse, 0, len(allModels))
	for _, model := range allModels {
		details := ModelDetailsResponse{
			Name:     model.Name,
			Provider: string(model.Provider),
		}
		if len(model.AccessibleByKeys) > 0 {
			details.AccessibleByKeys = model.AccessibleByKeys
		}
		// Soft-fail: catalog nil still returns models without capability enrichment.
		if modelCatalog != nil {
			if capabilities := modelCatalog.GetModelCapabilityEntryForModel(model.Name, model.Provider); capabilities != nil {
				details.ContextLength = capabilities.ContextLength
				details.MaxInputTokens = capabilities.MaxInputTokens
				details.MaxOutputTokens = capabilities.MaxOutputTokens
				details.Architecture = capabilities.Architecture
				details.IsDeprecated = capabilities.IsDeprecated
				details.AdditionalAttributes = capabilities.AdditionalAttributes
			}
		}
		responseModels = append(responseModels, details)
	}

	SendJSON(ctx, ListModelDetailsResponse{
		Models: responseModels,
		Total:  total,
	})
}

func (h *ProviderHandler) isModelDeprecated(model string, provider schemas.ModelProvider) bool {
	modelCatalog := h.inMemoryStore.ModelCatalog
	if modelCatalog == nil {
		return false
	}
	capabilities := modelCatalog.GetModelCapabilityEntryForModel(model, provider)
	return capabilities != nil && capabilities.IsDeprecated
}

// parseModelListQuery normalizes the management model-list query string and resolves
// any virtual key present in the request headers or `vks` query (VK IDs) to populate filters.
func (h *ProviderHandler) parseModelListQuery(ctx *fasthttp.RequestCtx, defaultLimit int) (modelListQuery, bool) {
	queryArgs := ctx.QueryArgs()
	rawProvider := string(queryArgs.Peek("provider"))
	var providersList []schemas.ModelProvider
	if rawProvider != "" {
		for _, p := range strings.Split(rawProvider, ",") {
			p = strings.TrimSpace(p)
			if p != "" {
				providersList = append(providersList, schemas.ModelProvider(p))
			}
		}
	}
	firstProvider := schemas.ModelProvider("")
	if len(providersList) > 0 {
		firstProvider = providersList[0]
	}
	query := modelListQuery{
		Provider:   firstProvider,
		Providers:  providersList,
		Query:      string(queryArgs.Peek("query")),
		Limit:      defaultLimit,
		Unfiltered: string(queryArgs.Peek("unfiltered")) == "true",
	}

	if keysRaw := queryArgs.Peek("keys"); len(keysRaw) > 0 {
		keyIDs := strings.Split(string(keysRaw), ",")
		query.KeyIDs = make([]string, 0, len(keyIDs))
		for _, keyID := range keyIDs {
			trimmedKeyID := strings.TrimSpace(keyID)
			if trimmedKeyID == "" {
				continue
			}
			query.KeyIDs = append(query.KeyIDs, trimmedKeyID)
		}
	}

	if len(queryArgs.Peek("limit")) > 0 {
		if limit, err := queryArgs.GetUint("limit"); err == nil {
			query.Limit = limit
		}
	}
	if len(queryArgs.Peek("offset")) > 0 {
		if offset, err := queryArgs.GetUint("offset"); err == nil {
			query.Offset = offset
		}
	}

	// Resolve virtual key from request headers and populate provider/model filters.
	if vkValue := governanceplugin.ParseVirtualKeyFromFastHTTPRequest(ctx); vkValue != nil {
		trimmedVKValue := strings.TrimSpace(*vkValue)

		if h.dbStore == nil {
			SendError(ctx, fasthttp.StatusServiceUnavailable, "database store unavailable")
			return query, false
		}

		vk, err := h.dbStore.GetVirtualKeyByValue(ctx, trimmedVKValue)
		if err != nil {
			if !errors.Is(err, configstore.ErrNotFound) {
				SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to resolve virtual key: %v", err))
				return query, false
			}
		}

		if vk != nil {
			query.HasVKFilter = true
			query.VKProviderConfigs = vk.ProviderConfigs
		}
	}

	// UI ModelMultiselect sends ?vks=<vk-id>,<vk-id> (IDs, not sk-uf values).
	if vksRaw := string(queryArgs.Peek("vks")); strings.TrimSpace(vksRaw) != "" {
		if h.dbStore == nil {
			SendError(ctx, fasthttp.StatusServiceUnavailable, "database store unavailable")
			return query, false
		}
		for _, rawID := range strings.Split(vksRaw, ",") {
			vkID := strings.TrimSpace(rawID)
			if vkID == "" {
				continue
			}
			vk, err := h.dbStore.GetVirtualKey(ctx, vkID)
			if err != nil {
				if errors.Is(err, configstore.ErrNotFound) {
					continue
				}
				SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("Failed to resolve virtual key id %s: %v", vkID, err))
				return query, false
			}
			if vk == nil {
				continue
			}
			query.HasVKFilter = true
			query.VKProviderConfigs = append(query.VKProviderConfigs, vk.ProviderConfigs...)
		}
	}

	return query, true
}

// listManagementModels lists models across one or all providers and applies the top-level limit.
func (h *ProviderHandler) listManagementModels(query modelListQuery) ([]listedModel, int, error) {
	providers := []schemas.ModelProvider{}
	if len(query.Providers) > 0 {
		providers = append(providers, query.Providers...)
	} else if query.Provider != "" {
		providers = append(providers, query.Provider)
	} else {
		var err error
		providers, err = h.inMemoryStore.GetAllProviders()
		if err != nil {
			return nil, 0, err
		}
	}

	// When a virtual key is present, restrict the provider list to those explicitly
	// permitted by the VK. An empty ProviderConfigs means no providers are allowed
	// (deny-by-default), so we return nothing even if providers are configured.
	if query.HasVKFilter {
		providers = slices.DeleteFunc(providers, func(p schemas.ModelProvider) bool {
			return !slices.ContainsFunc(query.VKProviderConfigs, func(pc tables.TableVirtualKeyProviderConfig) bool {
				return strings.EqualFold(pc.Provider, string(p))
			})
		})
	}

	slices.Sort(providers)

	models := make([]listedModel, 0)
	for _, provider := range providers {
		models = append(models, h.listManagementModelsForProvider(provider, query)...)
	}
	models = slices.DeleteFunc(models, func(model listedModel) bool {
		return h.isModelDeprecated(model.Name, model.Provider)
	})

	total := len(models)
	if query.Offset > 0 {
		if query.Offset >= len(models) {
			models = models[:0]
		} else {
			models = models[query.Offset:]
		}
	}
	if query.Limit > 0 && query.Limit < len(models) {
		models = models[:query.Limit]
	}

	return models, total, nil
}

// listManagementModelsForProvider applies provider-level model selection and key filtering.
func (h *ProviderHandler) listManagementModelsForProvider(
	provider schemas.ModelProvider,
	query modelListQuery,
) []listedModel {
	models := h.modelsManager.GetModelsForProvider(provider)
	if query.Unfiltered {
		models = h.modelsManager.GetUnfilteredModelsForProvider(provider)
	}

	// Apply VK-level model whitelist filtering across all matched VK provider configs.
	// A model is kept if ANY matching provider config allows it (OR across VKs).
	if query.HasVKFilter {
		models = slices.DeleteFunc(models, func(m string) bool {
			for _, pc := range query.VKProviderConfigs {
				if !strings.EqualFold(pc.Provider, string(provider)) {
					continue
				}
				if pc.AllowedModels.IsAllowed(m) {
					return false
				}
			}
			return true
		})
	}

	// unfiltered expands the model pool only — key filters still apply when keys= is set.
	if len(query.KeyIDs) == 0 {
		return buildListedModels(provider, models, nil, query.Query)
	}

	config, err := h.inMemoryStore.GetProviderConfigRaw(provider)
	if err != nil {
		logger.Warn("Failed to get config for provider %s: %v", provider, err)
		return buildListedModels(provider, models, nil, query.Query)
	}
	if config == nil {
		logger.Warn("Failed to get config for provider %s: nil provider config", provider)
		return buildListedModels(provider, models, nil, query.Query)
	}

	validKeyIDs := getValidKeyIDsForProvider(config, query.KeyIDs)
	if len(validKeyIDs) == 0 {
		return buildListedModels(provider, models, nil, query.Query)
	}

	filteredModels, accessByModel := filterModelsByKeysWithAccessMap(
		config,
		provider,
		h.inMemoryStore.ModelCatalog,
		models,
		validKeyIDs,
	)

	return buildListedModels(provider, filteredModels, accessByModel, query.Query)
}

// buildListedModels filters model names by query and projects them into internal rows.
func buildListedModels(
	provider schemas.ModelProvider,
	models []string,
	accessByModel map[string][]string,
	query string,
) []listedModel {
	listedModels := make([]listedModel, 0, len(models))
	for _, model := range models {
		if !matchesModelQuery(model, query) {
			continue
		}

		entry := listedModel{
			Name:     model,
			Provider: provider,
		}
		if len(accessByModel[model]) > 0 {
			entry.AccessibleByKeys = accessByModel[model]
		}
		listedModels = append(listedModels, entry)
	}
	return listedModels
}

// getModelParameters handles GET /api/models/parameters - Get model parameters for a specific model
// Query parameters:
//   - model: The model name to get parameters for (required)
func (h *ProviderHandler) getModelParameters(ctx *fasthttp.RequestCtx) {
	modelParam := string(ctx.QueryArgs().Peek("model"))
	if modelParam == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "model query parameter is required")
		return
	}

	if h.dbStore == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "database store not available")
		return
	}

	params, err := h.dbStore.GetModelParametersByModel(ctx, modelParam)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, fasthttp.StatusNotFound, fmt.Sprintf("no parameters found for model %s", modelParam))
			return
		}
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to get model parameters: %v", err))
		return
	}

	ctx.SetContentType("application/json")
	ctx.SetStatusCode(fasthttp.StatusOK)
	ctx.SetBodyString(params.Data)
}

// keyAllowsModelForList reports whether a provider key permits model for catalog listing.
// When a non-nil catalog is provided, it also checks whether any allowlisted
// model resolves to the same base model name as the queried model (alias matching).
func keyAllowsModelForList(key schemas.Key, model string, catalog *modelcatalog.ModelCatalog) bool {
	if key.BlacklistedModels.IsBlocked(model) {
		return false
	}
	if len(key.Models) > 0 {
		if key.Models.IsAllowed(model) {
			return true
		}
		// Catalog-aware alias matching: a key allowlisting "gpt-4o-2024-08-06"
		// should also grant access to its base model "gpt-4o" in listings.
		if catalog != nil {
			for _, allowed := range key.Models {
				if strings.EqualFold(
					catalog.GetBaseModelName(allowed),
					catalog.GetBaseModelName(model),
				) {
					return true
				}
			}
		}
		return false
	}
	return true
}

// matchesModelQuery applies the shared query match used by /api/models,
// /api/models/details, and /api/models/base.
func matchesModelQuery(model, query string) bool {
	if query == "" {
		return true
	}

	queryLower := strings.ToLower(query)
	queryNormalized := strings.ReplaceAll(strings.ReplaceAll(queryLower, "-", ""), "_", "")
	modelLower := strings.ToLower(model)
	modelNormalized := strings.ReplaceAll(strings.ReplaceAll(modelLower, "-", ""), "_", "")

	return strings.Contains(modelLower, queryLower) ||
		strings.Contains(modelNormalized, queryNormalized) ||
		fuzzyMatch(modelLower, queryLower)
}

// getValidKeyIDsForProvider keeps only enabled, known, deduplicated key IDs.
func getValidKeyIDsForProvider(config *configstore.ProviderConfig, keyIDs []string) []string {
	if config == nil || len(keyIDs) == 0 {
		return nil
	}

	existing := make(map[string]bool, len(config.Keys))
	for _, key := range config.Keys {
		if key.Enabled != nil && !*key.Enabled {
			continue
		}
		existing[key.ID] = true
	}

	valid := make([]string, 0, len(keyIDs))
	seen := make(map[string]bool, len(keyIDs))
	for _, keyID := range keyIDs {
		if keyID == "" || seen[keyID] {
			continue
		}
		seen[keyID] = true
		if existing[keyID] {
			valid = append(valid, keyID)
		}
	}
	return valid
}

// filterModelsByKeysWithAccessMap filters models based on key-level model restrictions
// and returns the exact key IDs that grant access to each returned model.
func filterModelsByKeysWithAccessMap(config *configstore.ProviderConfig, provider schemas.ModelProvider, modelCatalog *modelcatalog.ModelCatalog, models []string, keyIDs []string) ([]string, map[string][]string) {
	if config == nil {
		return []string{}, map[string][]string{}
	}

	keysByID := make(map[string]schemas.Key, len(config.Keys))
	for _, key := range config.Keys {
		if key.Enabled != nil && !*key.Enabled {
			continue
		}
		keysByID[key.ID] = key
	}

	type matchedKey struct {
		id  string
		key schemas.Key
	}

	matchedKeys := make([]matchedKey, 0, len(keyIDs))
	for _, keyID := range keyIDs {
		key, ok := keysByID[keyID]
		if !ok {
			continue
		}
		matchedKeys = append(matchedKeys, matchedKey{id: keyID, key: key})
	}
	if len(matchedKeys) == 0 {
		return []string{}, map[string][]string{}
	}

	filtered := make([]string, 0, len(models))
	accessByModel := make(map[string][]string, len(models))
	for _, model := range models {
		grantedBy := make([]string, 0, len(matchedKeys))
		for _, matched := range matchedKeys {
			if keyAllowsModelForList(matched.key, model, modelCatalog) {
				grantedBy = append(grantedBy, matched.id)
			}
		}
		if len(grantedBy) == 0 {
			continue
		}
		filtered = append(filtered, model)
		accessByModel[model] = grantedBy
	}
	return filtered, accessByModel
}

// ListBaseModelsResponse represents the response for listing base models
type ListBaseModelsResponse struct {
	Models []string `json:"models"`
	Total  int      `json:"total"`
}

// listBaseModels handles GET /api/models/base - List distinct base model names from the catalog
// Query parameters:
//   - query: Filter base models by name (case-insensitive partial match)
//   - limit: Maximum number of results to return (default: 1000)
func (h *ProviderHandler) listBaseModels(ctx *fasthttp.RequestCtx) {
	queryParam := string(ctx.QueryArgs().Peek("query"))
	limitParam := string(ctx.QueryArgs().Peek("limit"))

	limit := 1000
	if limitParam != "" {
		if n, err := ctx.QueryArgs().GetUint("limit"); err == nil {
			limit = n
		}
	}

	modelCatalog := h.inMemoryStore.ModelCatalog
	if modelCatalog == nil {
		SendJSON(ctx, ListBaseModelsResponse{Models: []string{}, Total: 0})
		return
	}

	baseModels := modelCatalog.GetDistinctActiveBaseModelNames()
	sort.Strings(baseModels)

	// Apply query filter if provided
	if queryParam != "" {
		filtered := []string{}
		for _, model := range baseModels {
			if matchesModelQuery(model, queryParam) {
				filtered = append(filtered, model)
			}
		}
		baseModels = filtered
	}

	total := len(baseModels)
	if limit > 0 && limit < len(baseModels) {
		baseModels = baseModels[:limit]
	}

	SendJSON(ctx, ListBaseModelsResponse{Models: baseModels, Total: total})
}

// reloadProviderAfterCreate performs a single bounded runtime reload after provider creation.
// ReloadProvider also refreshes model discovery, so create should not invoke a second discovery pass.
func (h *ProviderHandler) reloadProviderAfterCreate(ctx *fasthttp.RequestCtx, provider schemas.ModelProvider) error {
	ctxWithTimeout, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()

	_, err := h.modelsManager.ReloadProvider(ctxWithTimeout, provider)
	return err
}

// attemptModelDiscovery performs model discovery with timeout
func (h *ProviderHandler) attemptModelDiscovery(ctx *fasthttp.RequestCtx, provider schemas.ModelProvider, customProviderConfig *schemas.CustomProviderConfig) error {
	// Determine if we should attempt model discovery
	shouldDiscoverModels := customProviderConfig == nil ||
		!customProviderConfig.IsKeyLess

	if !shouldDiscoverModels {
		return nil
	}

	// Attempt model discovery with reasonable timeout
	ctxWithTimeout, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()

	_, err := h.modelsManager.ReloadProvider(ctxWithTimeout, provider)
	if err != nil {
		return err
	}

	return nil
}

func (h *ProviderHandler) getProviderResponseFromConfig(provider schemas.ModelProvider, config configstore.ProviderConfig, status ProviderStatus) ProviderResponse {
	if config.NetworkConfig == nil {
		config.NetworkConfig = &schemas.DefaultNetworkConfig
	}
	if config.ConcurrencyAndBufferSize == nil {
		config.ConcurrencyAndBufferSize = &schemas.DefaultConcurrencyAndBufferSize
	}

	// Prefer live health (active/error) over a stale stored Status like "unknown"
	// so POST/GET/list agree for newly created keyless providers (F3).
	storedStatus := strings.TrimSpace(config.Status)
	if storedStatus == "" || strings.EqualFold(storedStatus, "unknown") {
		storedStatus = status
	}
	return ProviderResponse{
		Name:                     provider,
		NetworkConfig:            *config.NetworkConfig,
		ConcurrencyAndBufferSize: *config.ConcurrencyAndBufferSize,
		ProxyConfig:              config.ProxyConfig,
		SendBackRawRequest:       config.SendBackRawRequest,
		SendBackRawResponse:      config.SendBackRawResponse,
		StoreRawRequestResponse:  config.StoreRawRequestResponse,
		CustomProviderConfig:     config.CustomProviderConfig,
		OpenAIConfig:             config.OpenAIConfig,
		ProviderStatus:           status,
		Status:                   storedStatus,
		Description:              config.Description,
		ConfigHash:               config.ConfigHash,
	}
}

func getProviderFromCtx(ctx *fasthttp.RequestCtx) (schemas.ModelProvider, error) {
	providerValue := ctx.UserValue("provider")
	if providerValue == nil {
		return "", fmt.Errorf("missing provider parameter")
	}
	providerStr, ok := providerValue.(string)
	if !ok {
		return "", fmt.Errorf("invalid provider parameter type")
	}

	decoded, err := url.PathUnescape(providerStr)
	if err != nil {
		return "", fmt.Errorf("invalid provider parameter encoding: %v", err)
	}

	return schemas.ModelProvider(decoded), nil
}

// normalizeProviderBaseURL cleans paste noise and strips a trailing /v1 for providers
// that append /v1/... paths, so pasted SDK URLs still connect every method
// (models, chat, embeddings, …). Gemini keeps /v1beta; Bedrock hosts are left alone
// aside from prepare + trailing-slash trim.
func normalizeProviderBaseURL(baseURL string, custom *schemas.CustomProviderConfig) string {
	baseType := ""
	if custom != nil {
		baseType = string(custom.BaseProviderType)
	}
	switch baseType {
	case "gemini":
		return providerUtils.NormalizeGeminiBaseURL(baseURL)
	case "cohere":
		return providerUtils.NormalizeCohereBaseURL(baseURL)
	case "bedrock":
		return strings.TrimRight(providerUtils.PrepareProviderBaseURL(baseURL), "/")
	default:
		return providerUtils.NormalizeOpenAICompatibleBaseURL(baseURL)
	}
}

// applyVersionedOpenAIPathOverrides handles OpenAI-format custom providers whose Base URL
// already carries its own API version (e.g. ".../api/paas/v4", ".../v1beta/openai",
// ".../v1/openai"). The OpenAI provider appends "/v1/<resource>" by default, which would
// 404 on such hosts, so the "/v1" prefix is dropped via request path overrides. Overrides the
// user already set are never replaced.
func applyVersionedOpenAIPathOverrides(baseURL string, custom *schemas.CustomProviderConfig) {
	if custom == nil || custom.BaseProviderType != schemas.OpenAI {
		return
	}
	if !providerUtils.BaseURLHasVersionSegment(baseURL) {
		return
	}
	if custom.RequestPathOverrides == nil {
		custom.RequestPathOverrides = make(map[schemas.RequestType]string)
	}
	for requestType, path := range providerUtils.VersionlessOpenAIPathOverrides() {
		if existing, ok := custom.RequestPathOverrides[requestType]; ok && strings.TrimSpace(existing) != "" {
			continue
		}
		custom.RequestPathOverrides[requestType] = path
	}
}

func validateRetryBackoff(networkConfig *schemas.NetworkConfig) error {
	if networkConfig != nil {
		if networkConfig.RetryBackoffInitial > 0 {
			if networkConfig.RetryBackoffInitial < lib.MinRetryBackoff {
				return fmt.Errorf("retry backoff initial must be at least %v", lib.MinRetryBackoff)
			}
			if networkConfig.RetryBackoffInitial > lib.MaxRetryBackoff {
				return fmt.Errorf("retry backoff initial must be at most %v", lib.MaxRetryBackoff)
			}
		}
		if networkConfig.RetryBackoffMax > 0 {
			if networkConfig.RetryBackoffMax < lib.MinRetryBackoff {
				return fmt.Errorf("retry backoff max must be at least %v", lib.MinRetryBackoff)
			}
			if networkConfig.RetryBackoffMax > lib.MaxRetryBackoff {
				return fmt.Errorf("retry backoff max must be at most %v", lib.MaxRetryBackoff)
			}
		}
		if networkConfig.RetryBackoffInitial > 0 && networkConfig.RetryBackoffMax > 0 {
			if networkConfig.RetryBackoffInitial > networkConfig.RetryBackoffMax {
				return fmt.Errorf("retry backoff initial must be less than or equal to retry backoff max")
			}
		}
	}
	return nil
}

// upsertModelCatalogEntries handles PUT /api/models/catalog — batch-upserts
// the additional_attributes JSON on the pricing rows keyed by
// (model, provider). Every requested (model, provider) must already exist in
// governance_model_pricing; the whole batch is rejected atomically if any
// entry is missing. An entry with an empty AdditionalAttributes map clears
// the column for that (model, provider).
func (h *ProviderHandler) upsertModelCatalogEntries(ctx *fasthttp.RequestCtx) {
	var payload []ModelPricingAttributesEntry
	if err := sonic.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}
	if len(payload) == 0 {
		SendError(ctx, fasthttp.StatusBadRequest, "At least one catalog entry is required")
		return
	}
	for i := range payload {
		payload[i].Model = strings.TrimSpace(payload[i].Model)
		payload[i].Provider = strings.TrimSpace(payload[i].Provider)
		if payload[i].Model == "" || payload[i].Provider == "" {
			SendError(ctx, fasthttp.StatusBadRequest, "model and provider are required for every catalog entry")
			return
		}
	}

	if err := h.modelsManager.UpsertModelPricingAttributes(ctx, payload); err != nil {
		msg := err.Error()
		if strings.Contains(msg, "no pricing row") {
			SendError(ctx, fasthttp.StatusBadRequest, "no pricing row for this model/provider — open Model Settings and run Force Sync (or wait for pricing sync), then retry")
			return
		}
		SendError(ctx, fasthttp.StatusInternalServerError, fmt.Sprintf("failed to upsert catalog entries: %v", err))
		return
	}
	ctx.SetStatusCode(fasthttp.StatusNoContent)
}
