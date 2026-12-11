package governance

import (
	"context"
	"fmt"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
)

// End-to-end "chat" tests for every way a virtual key can be assigned:
// user only, team only, business unit only, customer only, and the standalone (no parent) variants.
//
// Each test drives the real GovernancePlugin.EvaluateGovernanceRequest (VK identity, assignment
// check, customer / BU / team / user budgets) and then bills the request through the real
// UsageTracker, exactly like PreLLMHook / PostLLMHook do for a chat request.

const (
	e2eChatCost  = 4.0  // dollars billed per chat
	e2eSmallCap  = 10.0 // the budget under test: allows 3 chats (4 -> 8 -> 12), blocks the 4th
	e2eLargeCap  = 1000.0
	e2eProvider  = schemas.ModelProvider("openai")
	e2eModelName = "gpt-4o"
)

type e2eWorld struct {
	t       *testing.T
	gs      *LocalGovernanceStore
	plugin  *GovernancePlugin
	tracker *UsageTracker
	reqSeq  int
}

type e2eUser struct {
	id    string
	teams []string
}

func newE2EWorld(t *testing.T) *e2eWorld {
	t.Helper()
	logger := NewMockLogger()
	gs := &LocalGovernanceStore{logger: logger}
	resolver := &BudgetResolver{store: gs, logger: logger}
	tracker := &UsageTracker{store: gs, logger: logger, billed: make(map[string]time.Time)}
	return &e2eWorld{
		t:       t,
		gs:      gs,
		tracker: tracker,
		plugin:  &GovernancePlugin{store: gs, resolver: resolver, tracker: tracker, logger: logger},
	}
}

func (w *e2eWorld) budget(id string, limit float64) configstoreTables.TableBudget {
	w.gs.budgets.Store(id, &configstoreTables.TableBudget{ID: id, MaxLimit: limit, ResetDuration: "1M", LastReset: time.Now()})
	return configstoreTables.TableBudget{ID: id}
}

func (w *e2eWorld) usage(budgetID string) float64 {
	raw, ok := w.gs.budgets.Load(budgetID)
	if !ok {
		w.t.Fatalf("budget %s not found", budgetID)
	}
	return raw.(*configstoreTables.TableBudget).CurrentUsage
}

func (w *e2eWorld) addUser(id string, limit float64, teams ...string) e2eUser {
	b := w.budget("b-user-"+id, limit)
	w.gs.users.Store(id, &UserGovernance{BudgetID: &b.ID, TeamIDs: teams})
	return e2eUser{id: id, teams: teams}
}

// addTeam registers a team. customerID == "" makes it a standalone team.
func (w *e2eWorld) addTeam(id, customerID string, limit float64) {
	team := &configstoreTables.TableTeam{ID: id, Name: id, Budgets: []configstoreTables.TableBudget{w.budget("b-team-"+id, limit)}}
	if customerID != "" {
		team.CustomerID = &customerID
	}
	w.gs.teams.Store(id, team)
}

func (w *e2eWorld) addCustomer(id string, limit float64) {
	w.gs.customers.Store(id, &configstoreTables.TableCustomer{
		ID: id, Name: id, Budgets: []configstoreTables.TableBudget{w.budget("b-cust-"+id, limit)},
	})
}

// addBusinessUnit registers a unit and links its teams. customerID == "" makes it standalone.
func (w *e2eWorld) addBusinessUnit(id, customerID string, limit float64, teamIDs ...string) {
	w.budget("bu_"+id, limit)
	var cust *string
	if customerID != "" {
		cust = &customerID
	}
	index := map[string][]buStamp{}
	if cur := w.gs.businessUnitsByTeam.Load(); cur != nil {
		for k, v := range *cur {
			index[k] = append([]buStamp(nil), v...)
		}
	}
	for _, tid := range teamIDs {
		index[tid] = append(index[tid], buStamp{ID: id, CustomerID: cust})
	}
	w.gs.businessUnitsByTeam.Store(&index)
}

func (w *e2eWorld) addVK(value string, vk *configstoreTables.TableVirtualKey) {
	vk.ID = "vk-" + value
	vk.Name = "VK " + value
	vk.Value = *schemas.NewSecretVar(value)
	vk.Budgets = []configstoreTables.TableBudget{w.budget("b-vk-"+value, e2eLargeCap)}
	vk.ProviderConfigs = []configstoreTables.TableVirtualKeyProviderConfig{{
		Provider:      string(e2eProvider),
		AllowedModels: schemas.WhiteList{"*"},
	}}
	w.gs.virtualKeys.Store(value, vk)
	w.gs.virtualKeysByID.Store(vk.ID, vk)
}

// chat is one full request: governance evaluation, and on allow the usage is billed.
func (w *e2eWorld) chat(vkValue string, u e2eUser) *EvaluationResult {
	w.t.Helper()
	ctx := schemas.NewGatewayContext(context.Background(), time.Time{})
	ctx.SetValue(schemas.GatewayContextKeyUserID, u.id)
	ctx.SetValue(governanceUserTeamIDsContextKey, u.teams)

	result, gwErr := w.plugin.EvaluateGovernanceRequest(ctx, &EvaluationRequest{
		VirtualKey: vkValue, Provider: e2eProvider, Model: e2eModelName, UserID: u.id,
	}, schemas.ChatCompletionRequest)
	if result == nil {
		w.t.Fatalf("%s chat via %s: no evaluation result (error: %v)", u.id, vkValue, gwErr)
	}
	// Allow <=> no gateway error; every block carries the HTTP status the client would see.
	if (result.Decision == DecisionAllow) != (gwErr == nil) {
		w.t.Fatalf("%s via %s: decision %s but gateway error %v", u.id, vkValue, result.Decision, gwErr)
	}
	if gwErr != nil && gwErr.StatusCode != nil {
		want := map[Decision]int{
			DecisionVirtualKeyBlocked: 403, DecisionProviderBlocked: 403, DecisionModelBlocked: 403,
			DecisionBudgetExceeded: 402,
		}[result.Decision]
		if want != 0 && *gwErr.StatusCode != want {
			w.t.Fatalf("%s via %s: %s returned HTTP %d, want %d", u.id, vkValue, result.Decision, *gwErr.StatusCode, want)
		}
	}
	if result.Decision == DecisionAllow {
		w.reqSeq++
		w.tracker.UpdateUsage(context.Background(), &UsageUpdate{
			VirtualKey: vkValue, Provider: e2eProvider, Model: e2eModelName, Success: true,
			Cost: e2eChatCost, UserID: u.id, UserTeamIDs: u.teams,
			RequestID: fmt.Sprintf("req-%d", w.reqSeq),
		})
	}
	return result
}

func (w *e2eWorld) mustAllow(vk string, u e2eUser) {
	w.t.Helper()
	if r := w.chat(vk, u); r.Decision != DecisionAllow {
		w.t.Fatalf("%s via %s: want allow, got %s (%s)", u.id, vk, r.Decision, r.Reason)
	}
}

func (w *e2eWorld) mustBlock(vk string, u e2eUser, want Decision) *EvaluationResult {
	w.t.Helper()
	r := w.chat(vk, u)
	if r.Decision != want {
		w.t.Fatalf("%s via %s: want %s, got %s (%s)", u.id, vk, want, r.Decision, r.Reason)
	}
	return r
}

// exhaust chats until the budget under test is spent: 3 allowed chats, then the 4th is blocked.
func (w *e2eWorld) exhaust(vk string, u e2eUser) *EvaluationResult {
	w.t.Helper()
	for i := 1; i <= 3; i++ {
		w.mustAllow(vk, u)
	}
	return w.mustBlock(vk, u, DecisionBudgetExceeded)
}

func TestE2E_UserOnlyKey(t *testing.T) {
	w := newE2EWorld(t)
	w.addCustomer("cust-1", e2eLargeCap)
	w.addTeam("team-dev", "cust-1", e2eLargeCap)
	alice := w.addUser("alice", e2eSmallCap, "team-dev")
	bob := w.addUser("bob", e2eLargeCap, "team-dev")
	carol := w.addUser("carol", e2eLargeCap) // no team at all

	w.addVK("sk-alice", &configstoreTables.TableVirtualKey{UserIDs: []string{"alice"}})

	w.mustBlock("sk-alice", bob, DecisionVirtualKeyBlocked)
	w.mustBlock("sk-alice", carol, DecisionVirtualKeyBlocked)
	w.exhaust("sk-alice", alice)

	// Only the user, and the key's own budget, were billed.
	if got := w.usage("b-team-team-dev"); got != 0 {
		t.Fatalf("team billed %v through a user-only key, want 0", got)
	}
	if got := w.usage("b-cust-cust-1"); got != 0 {
		t.Fatalf("customer billed %v through a user-only key, want 0", got)
	}
}

func TestE2E_UserOnlyKey_StandaloneUserWithoutTeam(t *testing.T) {
	w := newE2EWorld(t)
	carol := w.addUser("carol", e2eSmallCap) // no team, no customer, no BU
	dave := w.addUser("dave", e2eLargeCap)

	w.addVK("sk-carol", &configstoreTables.TableVirtualKey{UserIDs: []string{"carol"}})

	w.mustBlock("sk-carol", dave, DecisionVirtualKeyBlocked)
	w.exhaust("sk-carol", carol)
}

func TestE2E_TeamOnlyKey(t *testing.T) {
	w := newE2EWorld(t)
	w.addCustomer("cust-1", e2eLargeCap)
	w.addTeam("team-dev", "cust-1", e2eSmallCap)
	w.addTeam("team-qa", "cust-1", e2eLargeCap)
	alice := w.addUser("alice", e2eLargeCap, "team-dev")
	bob := w.addUser("bob", e2eLargeCap, "team-qa")
	carol := w.addUser("carol", e2eLargeCap)

	teamID := "team-dev"
	w.addVK("sk-dev", &configstoreTables.TableVirtualKey{TeamID: &teamID})

	w.mustBlock("sk-dev", bob, DecisionVirtualKeyBlocked)
	w.mustBlock("sk-dev", carol, DecisionVirtualKeyBlocked)
	w.exhaust("sk-dev", alice)

	if got := w.usage("b-cust-cust-1"); got != 0 {
		t.Fatalf("team-only key billed the parent customer %v, want 0", got)
	}
	if got := w.usage("b-team-team-qa"); got != 0 {
		t.Fatalf("sibling team billed %v, want 0", got)
	}
}

func TestE2E_TeamOnlyKey_StandaloneTeam(t *testing.T) {
	w := newE2EWorld(t)
	w.addTeam("team-solo", "", e2eSmallCap) // no customer, no BU
	alice := w.addUser("alice", e2eLargeCap, "team-solo")
	bob := w.addUser("bob", e2eLargeCap)

	teamID := "team-solo"
	w.addVK("sk-solo", &configstoreTables.TableVirtualKey{TeamID: &teamID})

	w.mustBlock("sk-solo", bob, DecisionVirtualKeyBlocked)
	w.exhaust("sk-solo", alice)
}

func TestE2E_BusinessUnitOnlyKey(t *testing.T) {
	w := newE2EWorld(t)
	w.addCustomer("cust-1", e2eLargeCap)
	w.addTeam("team-bu", "", e2eLargeCap)
	w.addTeam("team-other", "cust-1", e2eLargeCap)
	w.addBusinessUnit("bu-1", "cust-1", e2eSmallCap, "team-bu")
	dave := w.addUser("dave", e2eLargeCap, "team-bu")
	erin := w.addUser("erin", e2eLargeCap, "team-other")

	w.addVK("sk-bu", &configstoreTables.TableVirtualKey{BusinessUnitIDs: []string{"bu-1"}})

	w.mustBlock("sk-bu", erin, DecisionVirtualKeyBlocked)
	w.exhaust("sk-bu", dave)

	if got := w.usage("b-cust-cust-1"); got != 0 {
		t.Fatalf("BU-only key billed the parent customer %v, want 0", got)
	}
}

func TestE2E_BusinessUnitOnlyKey_StandaloneBusinessUnit(t *testing.T) {
	w := newE2EWorld(t)
	w.addTeam("team-bu", "", e2eLargeCap)
	w.addBusinessUnit("bu-solo", "", e2eSmallCap, "team-bu") // no customer
	dave := w.addUser("dave", e2eLargeCap, "team-bu")
	frank := w.addUser("frank", e2eLargeCap)

	w.addVK("sk-bu", &configstoreTables.TableVirtualKey{BusinessUnitIDs: []string{"bu-solo"}})

	w.mustBlock("sk-bu", frank, DecisionVirtualKeyBlocked)
	w.exhaust("sk-bu", dave)
}

func TestE2E_CustomerOnlyKey(t *testing.T) {
	w := newE2EWorld(t)
	w.addCustomer("cust-1", e2eSmallCap)
	w.addCustomer("cust-2", e2eLargeCap)
	w.addTeam("team-dev", "cust-1", e2eLargeCap)
	w.addTeam("team-qa", "cust-1", e2eLargeCap)
	w.addTeam("team-out", "cust-2", e2eLargeCap)
	alice := w.addUser("alice", e2eLargeCap, "team-dev")
	bob := w.addUser("bob", e2eLargeCap, "team-qa")
	erin := w.addUser("erin", e2eLargeCap, "team-out")
	carol := w.addUser("carol", e2eLargeCap)

	w.addVK("sk-cust", &configstoreTables.TableVirtualKey{
		Customers: []configstoreTables.TableCustomer{{ID: "cust-1"}},
	})

	// People outside the customer cannot use it.
	w.mustBlock("sk-cust", erin, DecisionVirtualKeyBlocked)
	w.mustBlock("sk-cust", carol, DecisionVirtualKeyBlocked)

	// Teams under the customer share the customer budget: alice 4 + bob 4 + alice 4 = 12 >= 10.
	w.mustAllow("sk-cust", alice)
	w.mustAllow("sk-cust", bob)
	w.mustAllow("sk-cust", alice)
	w.mustBlock("sk-cust", alice, DecisionBudgetExceeded)
	w.mustBlock("sk-cust", bob, DecisionBudgetExceeded)

	if got := w.usage("b-cust-cust-2"); got != 0 {
		t.Fatalf("other customer billed %v, want 0", got)
	}
}

func TestE2E_CustomerOnlyKey_BusinessUnitTeamInsideCustomer(t *testing.T) {
	w := newE2EWorld(t)
	w.addCustomer("cust-1", e2eSmallCap)
	w.addTeam("team-bu", "", e2eLargeCap) // reaches the customer only through its business unit
	w.addBusinessUnit("bu-1", "cust-1", e2eLargeCap, "team-bu")
	dave := w.addUser("dave", e2eLargeCap, "team-bu")

	w.addVK("sk-cust", &configstoreTables.TableVirtualKey{
		Customers: []configstoreTables.TableCustomer{{ID: "cust-1"}},
	})

	w.exhaust("sk-cust", dave)
}

// Every key level can be combined; a spent personal budget blocks every key the user has.
func TestE2E_SpentUserBudgetBlocksEveryAssignmentMode(t *testing.T) {
	w := newE2EWorld(t)
	w.addCustomer("cust-1", e2eLargeCap)
	w.addTeam("team-dev", "cust-1", e2eLargeCap)
	alice := w.addUser("alice", e2eSmallCap, "team-dev")

	teamID := "team-dev"
	w.addVK("sk-user", &configstoreTables.TableVirtualKey{UserIDs: []string{"alice"}})
	w.addVK("sk-team", &configstoreTables.TableVirtualKey{TeamID: &teamID})
	w.addVK("sk-cust", &configstoreTables.TableVirtualKey{Customers: []configstoreTables.TableCustomer{{ID: "cust-1"}}})

	w.mustAllow("sk-user", alice)
	w.mustAllow("sk-team", alice)
	w.mustAllow("sk-cust", alice)
	for _, vk := range []string{"sk-user", "sk-team", "sk-cust"} {
		w.mustBlock(vk, alice, DecisionBudgetExceeded)
	}
}

func TestE2E_UnassignedKeyIsOpenAndUnknownKeyIsRejected(t *testing.T) {
	w := newE2EWorld(t)
	carol := w.addUser("carol", e2eLargeCap)
	w.addVK("sk-open", &configstoreTables.TableVirtualKey{})
	w.mustAllow("sk-open", carol)

	ctx := schemas.NewGatewayContext(context.Background(), time.Time{})
	_, gwErr := w.plugin.EvaluateGovernanceRequest(ctx, &EvaluationRequest{
		VirtualKey: "sk-missing", Provider: e2eProvider, Model: e2eModelName,
	}, schemas.ChatCompletionRequest)
	if gwErr == nil {
		t.Fatal("unknown virtual key was accepted")
	}
}

func TestE2E_ProviderAndModelAllowListAndInactiveKey(t *testing.T) {
	w := newE2EWorld(t)
	carol := w.addUser("carol", e2eLargeCap)

	w.addVK("sk-anthropic", &configstoreTables.TableVirtualKey{})
	vk, _ := w.gs.GetVirtualKey(context.Background(), "sk-anthropic")
	vk.ProviderConfigs = []configstoreTables.TableVirtualKeyProviderConfig{{
		Provider: "anthropic", AllowedModels: schemas.WhiteList{"claude-3-5-sonnet"},
	}}
	w.mustBlock("sk-anthropic", carol, DecisionProviderBlocked) // key only allows anthropic, chat is openai

	w.addVK("sk-off", &configstoreTables.TableVirtualKey{})
	off, _ := w.gs.GetVirtualKey(context.Background(), "sk-off")
	inactive := false
	off.IsActive = &inactive
	w.mustBlock("sk-off", carol, DecisionVirtualKeyBlocked)
}
