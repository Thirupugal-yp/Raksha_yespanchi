// Package governance provides utility functions for the governance plugin
package governance

import (
	"context"
	"fmt"
	"strings"

	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
	"github.com/valyala/fasthttp"
)

// ParseVirtualKeyFromFastHTTPRequest parses the virtual key from FastHTTP request headers.
// Parameters:
//   - req: The FastHTTP request containing headers to parse
//
// Returns:
//   - *string: The virtual key if found, nil otherwise
func ParseVirtualKeyFromFastHTTPRequest(req *fasthttp.RequestCtx) *string {
	vkHeader := string(req.Request.Header.Peek("x-uf-vk"))
	if vkHeader != "" && strings.HasPrefix(strings.ToLower(vkHeader), VirtualKeyPrefix) {
		return gateway.Ptr(vkHeader)
	}
	authHeader := string(req.Request.Header.Peek("Authorization"))
	if authHeader != "" {
		if strings.HasPrefix(strings.ToLower(authHeader), "bearer ") {
			authHeaderValue := strings.TrimSpace(authHeader[7:]) // Remove "Bearer " prefix
			if authHeaderValue != "" && strings.HasPrefix(strings.ToLower(authHeaderValue), VirtualKeyPrefix) {
				return gateway.Ptr(authHeaderValue)
			}
		}
	}
	xAPIKey := string(req.Request.Header.Peek("x-api-key"))
	if xAPIKey != "" && strings.HasPrefix(strings.ToLower(xAPIKey), VirtualKeyPrefix) {
		return gateway.Ptr(xAPIKey)
	}
	xGoogleAPIKey := string(req.Request.Header.Peek("x-goog-api-key"))
	if xGoogleAPIKey != "" && strings.HasPrefix(strings.ToLower(xGoogleAPIKey), VirtualKeyPrefix) {
		return gateway.Ptr(xGoogleAPIKey)
	}
	return nil
}

// IsModelRequiredForRequest checks if the requested model is required for this request
func IsModelRequiredForRequest(requestType schemas.RequestType) bool {
	// Here we will have to check for some requests which do not need model
	// For example, batches, container, files, videos, passthrough requests
	// For these requests, we will only check for provider filtering
	// Cached content list/retrieve/update/delete target a resource name (cachedContents/{id}),
	// not a model, so they carry no model to filter on; only create binds a cache to a model.
	if requestType == schemas.ListModelsRequest || requestType == schemas.MCPToolExecutionRequest || requestType == schemas.BatchCreateRequest || requestType == schemas.BatchListRequest || requestType == schemas.BatchRetrieveRequest || requestType == schemas.BatchCancelRequest || requestType == schemas.BatchResultsRequest || requestType == schemas.FileUploadRequest || requestType == schemas.FileListRequest || requestType == schemas.FileRetrieveRequest || requestType == schemas.FileDeleteRequest || requestType == schemas.FileContentRequest || requestType == schemas.ContainerCreateRequest || requestType == schemas.ContainerListRequest || requestType == schemas.ContainerRetrieveRequest || requestType == schemas.ContainerDeleteRequest || requestType == schemas.ContainerFileCreateRequest || requestType == schemas.ContainerFileListRequest || requestType == schemas.ContainerFileRetrieveRequest || requestType == schemas.ContainerFileContentRequest || requestType == schemas.ContainerFileDeleteRequest || requestType == schemas.CachedContentListRequest || requestType == schemas.CachedContentRetrieveRequest || requestType == schemas.CachedContentUpdateRequest || requestType == schemas.CachedContentDeleteRequest || requestType == schemas.VideoRetrieveRequest || requestType == schemas.VideoDownloadRequest || requestType == schemas.VideoListRequest || requestType == schemas.VideoDeleteRequest || requestType == schemas.VideoRemixRequest || requestType == schemas.PassthroughRequest || requestType == schemas.PassthroughStreamRequest {
		return false
	}
	return true
}

// getWeight safely dereferences a *float64 weight pointer, returning 1.0 as default if nil.
// This allows distinguishing between "not set" (nil -> 1.0) and "explicitly set to 0" (0.0).
func getWeight(w *float64) float64 {
	if w == nil {
		return 1.0
	}
	return *w
}

// stampGovernanceCtxFromVK copies team/customer identifiers from the VK onto ctx so
// downstream plugins (logging, observability) see the governance scope.
func stampGovernanceCtxFromVK(ctx *schemas.GatewayContext, vk *configstoreTables.TableVirtualKey) {
	if vk == nil {
		return
	}
	if vk.TeamID != nil {
		ctx.SetValue(schemas.GatewayContextKeyGovernanceTeamID, *vk.TeamID)
	}
	if vk.Team != nil {
		ctx.SetValue(schemas.GatewayContextKeyGovernanceTeamName, vk.Team.Name)
		if vk.Team.CustomerID != nil {
			ctx.SetValue(schemas.GatewayContextKeyGovernanceCustomerID, *vk.Team.CustomerID)
			if vk.Team.Customer != nil {
				ctx.SetValue(schemas.GatewayContextKeyGovernanceCustomerName, vk.Team.Customer.Name)
			}
		}
	} else {
		if vk.CustomerID != nil {
			ctx.SetValue(schemas.GatewayContextKeyGovernanceCustomerID, *vk.CustomerID)
		}
		if vk.Customer != nil {
			ctx.SetValue(schemas.GatewayContextKeyGovernanceCustomerName, vk.Customer.Name)
		}
	}
}

func teamIDFromVK(vk *configstoreTables.TableVirtualKey) string {
	if vk == nil {
		return ""
	}
	if vk.TeamID != nil && *vk.TeamID != "" {
		return *vk.TeamID
	}
	if vk.Team != nil {
		return vk.Team.ID
	}
	return ""
}

// stampGovernanceCtx stamps team/customer/BU identity from a VK onto the request context,
// then resolves the assigned user (if missing) and merges team membership for rankings.
func (p *GovernancePlugin) stampGovernanceCtx(ctx *schemas.GatewayContext, vk *configstoreTables.TableVirtualKey) {
	stampGovernanceCtxFromVK(ctx, vk)
	if local, ok := p.store.(*LocalGovernanceStore); ok {
		local.stampBusinessUnitsForTeam(ctx, teamIDFromVK(vk))
	}
	p.stampUserFromVKAssignment(ctx, vk)
	p.stampUserOrgMembership(ctx)
	if local, ok := p.store.(*LocalGovernanceStore); ok {
		local.stampBilledTeam(ctx, vk)
	}
}

// stampBilledTeam writes the team, business unit, and customer this request is charged to.
// Membership alone is not a charge: a user-only key clears team/BU/customer, and a team-only
// key keeps the billed team while clearing the parent customer and business unit.
func (gs *LocalGovernanceStore) stampBilledTeam(ctx *schemas.GatewayContext, vk *configstoreTables.TableVirtualKey) {
	if ctx == nil || vk == nil {
		return
	}
	member, _ := ctx.Value(governanceUserTeamIDsContextKey).([]string)
	teamID := gs.billedTeam(ctx, vk)
	// No session membership: keep the VK-derived labels used by raw key calls.
	if teamID == "" && len(member) == 0 {
		return
	}

	teamName := ""
	if teamID != "" {
		if v, ok := gs.teams.Load(teamID); ok && v != nil {
			if team, ok := v.(*configstoreTables.TableTeam); ok && team != nil {
				teamName = team.Name
			}
		}
		if teamName == "" {
			teamName = teamID
		}
	}
	ctx.SetValue(schemas.GatewayContextKeyGovernanceTeamID, teamID)
	ctx.SetValue(schemas.GatewayContextKeyGovernanceTeamName, teamName)
	if teamID == "" {
		ctx.SetValue(schemas.GatewayContextKeyGovernanceTeamIDs, []string{})
		ctx.SetValue(schemas.GatewayContextKeyGovernanceTeamNames, []string{})
	} else {
		ctx.SetValue(schemas.GatewayContextKeyGovernanceTeamIDs, []string{teamID})
		ctx.SetValue(schemas.GatewayContextKeyGovernanceTeamNames, []string{teamName})
	}

	customerID, customerName := "", ""
	if ids := gs.billedCustomerIDs(ctx, vk, teamID); len(ids) > 0 {
		customerID = ids[0]
		if v, ok := gs.customers.Load(customerID); ok && v != nil {
			if customer, ok := v.(*configstoreTables.TableCustomer); ok && customer != nil {
				customerName = customer.Name
			}
		}
		if customerName == "" {
			customerName = customerID
		}
	}
	ctx.SetValue(schemas.GatewayContextKeyGovernanceCustomerID, customerID)
	ctx.SetValue(schemas.GatewayContextKeyGovernanceCustomerName, customerName)
	if customerID == "" {
		ctx.SetValue(schemas.GatewayContextKeyGovernanceCustomerIDs, []string{})
		ctx.SetValue(schemas.GatewayContextKeyGovernanceCustomerNames, []string{})
	} else {
		ctx.SetValue(schemas.GatewayContextKeyGovernanceCustomerIDs, []string{customerID})
		ctx.SetValue(schemas.GatewayContextKeyGovernanceCustomerNames, []string{customerName})
	}

	buIDs := gs.billedBusinessUnitIDs(vk, teamID)
	buNames := make([]string, 0, len(buIDs))
	if index := gs.businessUnitsByTeam.Load(); index != nil && teamID != "" {
		for _, buID := range buIDs {
			name := buID
			for _, bu := range (*index)[teamID] {
				if bu.ID == buID && bu.Name != "" {
					name = bu.Name
					break
				}
			}
			buNames = append(buNames, name)
		}
	} else {
		for _, buID := range buIDs {
			buNames = append(buNames, buID)
		}
	}
	if len(buIDs) == 0 {
		ctx.SetValue(schemas.GatewayContextKeyGovernanceBusinessUnitID, "")
		ctx.SetValue(schemas.GatewayContextKeyGovernanceBusinessUnitName, "")
		ctx.SetValue(schemas.GatewayContextKeyGovernanceBusinessUnitIDs, []string{})
		ctx.SetValue(schemas.GatewayContextKeyGovernanceBusinessUnitNames, []string{})
		return
	}
	ctx.SetValue(schemas.GatewayContextKeyGovernanceBusinessUnitID, buIDs[0])
	ctx.SetValue(schemas.GatewayContextKeyGovernanceBusinessUnitName, buNames[0])
	ctx.SetValue(schemas.GatewayContextKeyGovernanceBusinessUnitIDs, buIDs)
	ctx.SetValue(schemas.GatewayContextKeyGovernanceBusinessUnitNames, buNames)
}

// stampUserFromVKAssignment sets user_id/user_name from governance_virtual_key_users when
// the request has a VK but no session/header user and the VK is assigned to exactly one user.
func (p *GovernancePlugin) stampUserFromVKAssignment(ctx *schemas.GatewayContext, vk *configstoreTables.TableVirtualKey) {
	if ctx == nil || vk == nil || p.configStore == nil {
		return
	}
	// A named requester without a user row (env bootstrap admin) must not be charged as the VK's user.
	if gateway.GetStringFromContext(ctx, schemas.GatewayContextKeyUserID) != "" ||
		gateway.GetStringFromContext(ctx, schemas.GatewayContextKeyUserName) != "" {
		return
	}
	ws, ok := configstore.AsWorkspaceStore(p.configStore)
	if !ok || ws == nil {
		return
	}
	links, err := ws.ListVirtualKeyUsers(ctx, vk.ID)
	// Only infer the user for single-user keys: the inferred user's personal budget and rate
	// limit are enforced and charged, and a shared key cannot tell which of its users called.
	if err != nil || len(links) != 1 {
		return
	}
	uid := links[0].UserID
	if uid == "" {
		return
	}
	ctx.SetValue(schemas.GatewayContextKeyUserID, uid)
	if user, gerr := p.configStore.GetUserByID(ctx, uid); gerr == nil && user != nil {
		name := user.Username
		if name == "" {
			name = user.Email
		}
		if name != "" {
			ctx.SetValue(schemas.GatewayContextKeyUserName, name)
		}
	}
}

// stampUserOrgMembership loads governance_team_members for the request user.
// The membership list is only for billing decisions. Log team/BU/customer labels
// are written later from the entities the request is actually charged to.
func (p *GovernancePlugin) stampUserOrgMembership(ctx *schemas.GatewayContext) {
	if ctx == nil || p.configStore == nil {
		return
	}
	userID := gateway.GetStringFromContext(ctx, schemas.GatewayContextKeyUserID)
	if userID == "" {
		if uid, ok := ctx.Value(schemas.GatewayContextKeyUserID).(string); ok {
			userID = uid
		}
	}
	if userID == "" {
		if uid, ok := ctx.Value(string(schemas.GatewayContextKeyUserID)).(string); ok {
			userID = uid
		}
	}
	if userID == "" {
		if uid, ok := ctx.Value("user_id").(string); ok {
			userID = uid
		}
	}
	if userID == "" {
		return
	}
	ws, ok := configstore.AsWorkspaceStore(p.configStore)
	if !ok || ws == nil {
		return
	}
	links, err := ws.ListTeamsForUser(ctx, userID)
	if err != nil || len(links) == 0 {
		return
	}

	memberTeamIDs := make([]string, 0, len(links))
	for _, link := range links {
		if link.TeamID != "" {
			memberTeamIDs = append(memberTeamIDs, link.TeamID)
		}
	}
	ctx.SetValue(governanceUserTeamIDsContextKey, memberTeamIDs)
}

// filterModelsForVirtualKey filters models based on virtual key's provider configs
// Returns only models that are allowed by the virtual key's ProviderConfigs
func (p *GovernancePlugin) filterModelsForVirtualKey(
	ctx context.Context,
	models []schemas.Model,
	virtualKeyValue string,
) []schemas.Model {
	// Get virtual key configuration
	vk, exists := p.store.GetVirtualKey(ctx, virtualKeyValue)
	if !exists {
		p.logger.Warn("[Governance] Virtual key not found for list models filtering: %s", virtualKeyValue)
		return []schemas.Model{} // VK not found, return empty list
	}

	// Empty ProviderConfigs means no models are allowed (deny-by-default)
	if len(vk.ProviderConfigs) == 0 {
		return []schemas.Model{}
	}

	// Filter models based on ProviderConfigs
	filteredModels := make([]schemas.Model, 0, len(models))
	for _, model := range models {
		provider, modelName := schemas.ParseModelString(model.ID, "")

		// Pre-pass: if any matching config blacklists the model, block it entirely.
		isBlocked := false
		for _, pc := range vk.ProviderConfigs {
			if pc.Provider == string(provider) && pc.BlacklistedModels.IsBlocked(modelName) {
				isBlocked = true
				break
			}
		}
		if isBlocked {
			continue
		}

		// Allowlist check — model is allowed if any matching config permits it.
		isAllowed := false
		for _, pc := range vk.ProviderConfigs {
			if pc.Provider == string(provider) {
				if p.modelCatalog != nil && p.inMemoryStore != nil {
					providerConfig, ok := p.inMemoryStore.GetConfiguredProviders()[provider]
					providerConfigPtr := &providerConfig
					if !ok {
						providerConfigPtr = nil
					}
					if p.modelCatalog.IsModelAllowedForProvider(provider, modelName, providerConfigPtr, pc.AllowedModels) {
						isAllowed = true
						break
					}
				} else {
					if pc.AllowedModels.IsAllowed(modelName) {
						isAllowed = true
						break
					}
				}
			}
		}

		if isAllowed {
			filteredModels = append(filteredModels, model)
		}
	}

	return filteredModels
}

// validateRequiredHeaders checks that all configured required headers are present in the request.
// Headers are compared case-insensitively (both sides lowercased).
// Returns a GatewayError with status 400 if any required headers are missing, or nil if all present.
func (p *GovernancePlugin) validateRequiredHeaders(ctx *schemas.GatewayContext) *schemas.GatewayError {
	if p.requiredHeaders == nil || len(*p.requiredHeaders) == 0 {
		return nil
	}
	headers, _ := ctx.Value(schemas.GatewayContextKeyRequestHeaders).(map[string]string)
	if headers == nil {
		headers = map[string]string{}
	}
	var missing []string
	for _, h := range *p.requiredHeaders {
		if _, ok := headers[strings.ToLower(h)]; !ok {
			missing = append(missing, h)
		}
	}
	if len(missing) > 0 {
		return &schemas.GatewayError{
			Type:       gateway.Ptr("missing_required_headers"),
			StatusCode: gateway.Ptr(400),
			Error: &schemas.ErrorField{
				Message: fmt.Sprintf("missing required headers: %s", strings.Join(missing, ", ")),
			},
		}
	}
	return nil
}
