package handlers

import (
	"context"
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/plugins/governance"
)

type modelConfigTestGovMgr struct {
	*regressionGovMgr
	store configstore.ConfigStore
}

func (m *modelConfigTestGovMgr) ReloadModelConfig(ctx context.Context, id string) (*configstoreTables.TableModelConfig, error) {
	return m.store.GetModelConfigByID(ctx, id)
}

func i64(v int64) *int64   { return &v }
func str(v string) *string { return &v }

func TestValidateBudgetRejectionsAreClientErrors(t *testing.T) {
	bad := []configstoreTables.TableBudget{
		{MaxLimit: -1, ResetDuration: "1h"},
		{MaxLimit: 1, ResetDuration: ""},
		{MaxLimit: 1, ResetDuration: "banana"},
	}
	for i := range bad {
		err := validateBudget(&bad[i])
		var bre *badRequestError
		if err == nil || !errors.As(err, &bre) {
			t.Errorf("case %d: expected *badRequestError (HTTP 400), got %v", i, err)
		}
	}
	if err := validateBudget(&configstoreTables.TableBudget{MaxLimit: 0, ResetDuration: "1h"}); err != nil {
		t.Fatalf("zero budget rejected: %v", err)
	}
	if err := validateBudget(&configstoreTables.TableBudget{MaxLimit: 0.0001, ResetDuration: "1h"}); err != nil {
		t.Fatalf("valid budget rejected: %v", err)
	}
}

func TestValidateRateLimitRejectionsAreClientErrors(t *testing.T) {
	bad := []configstoreTables.TableRateLimit{
		{TokenMaxLimit: i64(-5), TokenResetDuration: str("1m")},
		{TokenMaxLimit: i64(10)}, // missing reset duration
		{RequestMaxLimit: i64(-1), RequestResetDuration: str("1m")},
		{RequestMaxLimit: i64(3), RequestResetDuration: str("nope")},
	}
	for i := range bad {
		err := validateRateLimit(&bad[i])
		var bre *badRequestError
		if err == nil || !errors.As(err, &bre) {
			t.Errorf("case %d: expected *badRequestError (HTTP 400), got %v", i, err)
		}
	}
	zero := configstoreTables.TableRateLimit{TokenMaxLimit: i64(0), TokenResetDuration: str("1m"), RequestMaxLimit: i64(0), RequestResetDuration: str("1m")}
	if err := validateRateLimit(&zero); err != nil {
		t.Fatalf("zero rate limit rejected: %v", err)
	}
	ok := configstoreTables.TableRateLimit{TokenMaxLimit: i64(200), TokenResetDuration: str("1m"), RequestMaxLimit: i64(3), RequestResetDuration: str("1m")}
	if err := validateRateLimit(&ok); err != nil {
		t.Fatalf("valid rate limit rejected: %v", err)
	}
}

func TestModelConfigHandlersValidationConflictAndLiveOverlay(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	ctx := context.Background()

	// Seed provider configs so provider-scoped create/update can verify provider existence cleanly.
	if err := store.AddProvider(ctx, schemas.ModelProvider("openai"), configstore.ProviderConfig{}); err != nil {
		t.Fatalf("AddProvider(openai): %v", err)
	}
	if err := store.AddProvider(ctx, schemas.ModelProvider("anthropic"), configstore.ProviderConfig{}); err != nil {
		t.Fatalf("AddProvider(anthropic): %v", err)
	}

	govMgr := &modelConfigTestGovMgr{
		regressionGovMgr: newRegressionGovMgr(),
		store:            store,
	}
	h, err := NewGovernanceHandler(govMgr, store, nil)
	if err != nil {
		t.Fatalf("NewGovernanceHandler: %v", err)
	}

	// 1. Reject empty-limit create (no budgets and no token/request limits) with 400.
	emptyCtx := newRegHTTPCtx("POST", "/api/governance/model-configs", []byte(`{"model_name":"gpt-4o","rate_limit":{}}`))
	h.createModelConfig(emptyCtx)
	if emptyCtx.Response.StatusCode() != 400 {
		t.Fatalf("empty limits create status = %d, want 400 (%s)", emptyCtx.Response.StatusCode(), emptyCtx.Response.Body())
	}

	// Reject whitespace-only model_name with 400.
	wsCtx := newRegHTTPCtx("POST", "/api/governance/model-configs", []byte(`{"model_name":"   ","budgets":[{"max_limit":10,"reset_duration":"1M"}]}`))
	h.createModelConfig(wsCtx)
	if wsCtx.Response.StatusCode() != 400 {
		t.Fatalf("whitespace model_name status = %d, want 400 (%s)", wsCtx.Response.StatusCode(), wsCtx.Response.Body())
	}

	// 2. Create two configs so we can test duplicate conflict on updateModelConfig.
	c1Ctx := newRegHTTPCtx("POST", "/api/governance/model-configs", []byte(`{"model_name":"gpt-4o","budgets":[{"max_limit":25,"reset_duration":"1M"}],"rate_limit":{"token_max_limit":1000,"token_reset_duration":"1h"}}`))
	h.createModelConfig(c1Ctx)
	if c1Ctx.Response.StatusCode() != 200 {
		t.Fatalf("create mc1 status = %d (%s)", c1Ctx.Response.StatusCode(), c1Ctx.Response.Body())
	}
	var c1Resp struct {
		ModelConfig configstoreTables.TableModelConfig `json:"model_config"`
	}
	if err := json.Unmarshal(c1Ctx.Response.Body(), &c1Resp); err != nil {
		t.Fatalf("decode mc1: %v", err)
	}

	c2Ctx := newRegHTTPCtx("POST", "/api/governance/model-configs", []byte(`{"model_name":"gpt-4.1","budgets":[{"max_limit":50,"reset_duration":"1d"}]}`))
	h.createModelConfig(c2Ctx)
	if c2Ctx.Response.StatusCode() != 200 {
		t.Fatalf("create mc2 status = %d (%s)", c2Ctx.Response.StatusCode(), c2Ctx.Response.Body())
	}
	var c2Resp struct {
		ModelConfig configstoreTables.TableModelConfig `json:"model_config"`
	}
	if err := json.Unmarshal(c2Ctx.Response.Body(), &c2Resp); err != nil {
		t.Fatalf("decode mc2: %v", err)
	}

	// 3. Updating mc2 to collide with mc1 (model_name="gpt-4o", provider=nil, scope="global") must return 409.
	conflictCtx := newRegHTTPCtx("PUT", "/api/governance/model-configs/"+c2Resp.ModelConfig.ID, []byte(`{"model_name":"gpt-4o"}`))
	conflictCtx.SetUserValue("mc_id", c2Resp.ModelConfig.ID)
	h.updateModelConfig(conflictCtx)
	if conflictCtx.Response.StatusCode() != 409 {
		t.Fatalf("update identity conflict status = %d, want 409 (%s)", conflictCtx.Response.StatusCode(), conflictCtx.Response.Body())
	}

	// Updating mc2 with a valid provider rename + empty limits must return 400 (cannot clear all limits).
	clearAllCtx := newRegHTTPCtx("PUT", "/api/governance/model-configs/"+c2Resp.ModelConfig.ID, []byte(`{"budgets":[]}`))
	clearAllCtx.SetUserValue("mc_id", c2Resp.ModelConfig.ID)
	h.updateModelConfig(clearAllCtx)
	if clearAllCtx.Response.StatusCode() != 400 {
		t.Fatalf("update removing all limits status = %d, want 400 (%s)", clearAllCtx.Response.StatusCode(), clearAllCtx.Response.Body())
	}

	// Updating mc2 with an unknown provider must return 400, while a valid provider succeeds.
	badProvCtx := newRegHTTPCtx("PUT", "/api/governance/model-configs/"+c2Resp.ModelConfig.ID, []byte(`{"provider":"does-not-exist"}`))
	badProvCtx.SetUserValue("mc_id", c2Resp.ModelConfig.ID)
	h.updateModelConfig(badProvCtx)
	if badProvCtx.Response.StatusCode() != 400 {
		t.Fatalf("update unknown provider status = %d, want 400 (%s)", badProvCtx.Response.StatusCode(), badProvCtx.Response.Body())
	}
	goodProvCtx := newRegHTTPCtx("PUT", "/api/governance/model-configs/"+c2Resp.ModelConfig.ID, []byte(`{"provider":"anthropic"}`))
	goodProvCtx.SetUserValue("mc_id", c2Resp.ModelConfig.ID)
	h.updateModelConfig(goodProvCtx)
	if goodProvCtx.Response.StatusCode() != 200 {
		t.Fatalf("update valid provider status = %d, want 200 (%s)", goodProvCtx.Response.StatusCode(), goodProvCtx.Response.Body())
	}

	// 4. Overlay live in-memory usage on DB paginated getModelConfigs + getModelConfig.
	budgetID := c1Resp.ModelConfig.Budgets[0].ID
	rlID := c1Resp.ModelConfig.RateLimit.ID
	govMgr.govData = &governance.GovernanceData{
		Budgets: map[string]*configstoreTables.TableBudget{
			budgetID: {ID: budgetID, MaxLimit: 25, ResetDuration: "1M", CurrentUsage: 12.34, LastReset: time.Now()},
		},
		RateLimits: map[string]*configstoreTables.TableRateLimit{
			rlID: {ID: rlID, TokenMaxLimit: i64(1000), TokenCurrentUsage: 777, RequestMaxLimit: i64(100), RequestCurrentUsage: 19},
		},
	}

	// Paginated DB path
	listCtx := newRegHTTPCtx("GET", "/api/governance/model-configs?limit=25&offset=0", nil)
	h.getModelConfigs(listCtx)
	if listCtx.Response.StatusCode() != 200 {
		t.Fatalf("getModelConfigs paginated status = %d (%s)", listCtx.Response.StatusCode(), listCtx.Response.Body())
	}
	var listResp struct {
		ModelConfigs []configstoreTables.TableModelConfig `json:"model_configs"`
	}
	if err := json.Unmarshal(listCtx.Response.Body(), &listResp); err != nil {
		t.Fatalf("decode listResp: %v", err)
	}
	var matched *configstoreTables.TableModelConfig
	for i := range listResp.ModelConfigs {
		if listResp.ModelConfigs[i].ID == c1Resp.ModelConfig.ID {
			matched = &listResp.ModelConfigs[i]
			break
		}
	}
	if matched == nil || len(matched.Budgets) == 0 || matched.Budgets[0].CurrentUsage != 12.34 {
		t.Fatalf("expected paginated getModelConfigs to overlay live CurrentUsage=12.34, got %+v", matched)
	}
	if matched.RateLimit == nil || matched.RateLimit.TokenCurrentUsage != 777 {
		t.Fatalf("expected paginated getModelConfigs to overlay live TokenCurrentUsage=777, got %+v", matched.RateLimit)
	}

	// Single getModelConfig DB path
	getOneCtx := newRegHTTPCtx("GET", "/api/governance/model-configs/"+c1Resp.ModelConfig.ID, nil)
	getOneCtx.SetUserValue("mc_id", c1Resp.ModelConfig.ID)
	h.getModelConfig(getOneCtx)
	if getOneCtx.Response.StatusCode() != 200 {
		t.Fatalf("getModelConfig status = %d (%s)", getOneCtx.Response.StatusCode(), getOneCtx.Response.Body())
	}
	var oneResp struct {
		ModelConfig configstoreTables.TableModelConfig `json:"model_config"`
	}
	if err := json.Unmarshal(getOneCtx.Response.Body(), &oneResp); err != nil {
		t.Fatalf("decode oneResp: %v", err)
	}
	if len(oneResp.ModelConfig.Budgets) == 0 || oneResp.ModelConfig.Budgets[0].CurrentUsage != 12.34 ||
		oneResp.ModelConfig.RateLimit == nil || oneResp.ModelConfig.RateLimit.TokenCurrentUsage != 777 {
		t.Fatalf("expected getModelConfig to overlay live counters, got %+v", oneResp.ModelConfig)
	}
}
