package handlers

import (
	"context"
	"strings"
	"testing"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
)

type allocationStore struct {
	configstore.ConfigStore
	customer *tables.TableCustomer
	teams    []tables.TableTeam
	units    []tables.TableBusinessUnit
	users    map[string]*tables.TableUser
	members  map[string][]tables.TableTeamMember
}

func (s *allocationStore) GetCustomer(ctx context.Context, id string) (*tables.TableCustomer, error) {
	if s.customer == nil || s.customer.ID != id {
		return nil, configstore.ErrNotFound
	}
	return s.customer, nil
}

func (s *allocationStore) GetTeams(ctx context.Context, customerID string) ([]tables.TableTeam, error) {
	if customerID == "" {
		return s.teams, nil
	}
	var out []tables.TableTeam
	for _, t := range s.teams {
		if t.CustomerID != nil && *t.CustomerID == customerID {
			out = append(out, t)
		}
	}
	return out, nil
}

func (s *allocationStore) GetTeam(ctx context.Context, id string) (*tables.TableTeam, error) {
	for i := range s.teams {
		if s.teams[i].ID == id {
			return &s.teams[i], nil
		}
	}
	return nil, configstore.ErrNotFound
}

func (s *allocationStore) ListBusinessUnits(ctx context.Context) ([]tables.TableBusinessUnit, error) {
	return s.units, nil
}

func (s *allocationStore) GetBusinessUnit(ctx context.Context, id string) (*tables.TableBusinessUnit, error) {
	for i := range s.units {
		if s.units[i].ID == id {
			return &s.units[i], nil
		}
	}
	return nil, configstore.ErrNotFound
}

func (s *allocationStore) GetUserByID(ctx context.Context, id string) (*tables.TableUser, error) {
	if s.users == nil {
		return nil, configstore.ErrNotFound
	}
	u, ok := s.users[id]
	if !ok || u == nil {
		return nil, configstore.ErrNotFound
	}
	return u, nil
}

func (s *allocationStore) ListTeamMembers(ctx context.Context, teamID string) ([]tables.TableTeamMember, error) {
	if s.members == nil {
		return nil, nil
	}
	return s.members[teamID], nil
}

func (s *allocationStore) ListTeamsForUser(ctx context.Context, userID string) ([]tables.TableTeamMember, error) {
	var out []tables.TableTeamMember
	for _, members := range s.members {
		for _, m := range members {
			if m.UserID == userID {
				out = append(out, m)
			}
		}
	}
	return out, nil
}

type userTeamsWS struct {
	configstore.WorkspaceStore
	links []tables.TableTeamMember
}

func (w *userTeamsWS) ListTeamsForUser(ctx context.Context, userID string) ([]tables.TableTeamMember, error) {
	return w.links, nil
}

func TestUserMayBeInOnlyOneTeamPerCustomer(t *testing.T) {
	bank := "bank"
	h := &GovernanceHandler{configStore: &allocationStore{teams: []tables.TableTeam{
		{ID: "dev", Name: "Developers", CustomerID: &bank},
		{ID: "qa", Name: "QA", CustomerID: &bank},
		{ID: "solo", Name: "Solo"},
	}}}
	ws := &userTeamsWS{links: []tables.TableTeamMember{{TeamID: "dev", UserID: "ravi"}, {TeamID: "solo", UserID: "ravi"}}}

	if other, err := h.conflictingCustomerTeam(context.Background(), ws, "ravi", bank, "qa"); err != nil || other != "Developers" {
		t.Fatalf("adding ravi to QA under the same customer: conflict = %q, %v; want Developers", other, err)
	}
	if other, _ := h.conflictingCustomerTeam(context.Background(), ws, "ravi", bank, "dev"); other != "" {
		t.Fatalf("re-adding ravi to his own team conflicts with %q", other)
	}
	if other, _ := h.conflictingCustomerTeam(context.Background(), ws, "ravi", "other-customer", "x"); other != "" {
		t.Fatalf("a team under another customer conflicts with %q", other)
	}
}

func monthly(limit float64) []tables.TableBudget {
	return []tables.TableBudget{{MaxLimit: limit, ResetDuration: "1M"}}
}

func buBudget(limit float64) map[string]any {
	return map[string]any{"max_limit": limit, "reset_duration": "1M"}
}

func newAllocationHandler() *GovernanceHandler {
	cust := "cust"
	return &GovernanceHandler{configStore: &allocationStore{
		customer: &tables.TableCustomer{ID: cust, Budgets: monthly(1000)},
		teams: []tables.TableTeam{
			{ID: "t1", CustomerID: &cust, Budgets: monthly(200)},
			{ID: "t2", CustomerID: &cust, Budgets: monthly(300)},
			{ID: "t3", CustomerID: &cust, Budgets: monthly(200)},
		},
	}}
}

func TestTeamBudgetsMayFillCustomerBudget(t *testing.T) {
	h := newAllocationHandler()
	if err := h.checkCustomerBudgetAllocation(context.Background(), "cust", "", map[string]float64{"1M": 300}, nil); err != nil {
		t.Fatalf("200+300+200+300 = 1000 should fit the customer budget: %v", err)
	}
}

func TestTeamBudgetsCannotExceedCustomerBudget(t *testing.T) {
	h := newAllocationHandler()
	err := h.checkCustomerBudgetAllocation(context.Background(), "cust", "", map[string]float64{"1M": 301}, nil)
	if err == nil || !strings.Contains(err.Error(), "available for this team: $300.00") {
		t.Fatalf("expected over-allocation error with $300 available, got %v", err)
	}
}

func TestEditedTeamReplacesItsOwnBudget(t *testing.T) {
	h := newAllocationHandler()
	if err := h.checkCustomerBudgetAllocation(context.Background(), "cust", "t2", map[string]float64{"1M": 600}, nil); err != nil {
		t.Fatalf("t2 raised to 600 gives 200+600+200 = 1000: %v", err)
	}
}

func TestCustomerBudgetCannotDropBelowTeams(t *testing.T) {
	h := newAllocationHandler()
	if err := h.checkCustomerBudgetAllocation(context.Background(), "cust", "", nil, map[string]float64{"1M": 699}); err == nil {
		t.Fatal("customer budget 699 is below the 700 already allotted to teams")
	}
	if err := h.checkCustomerBudgetAllocation(context.Background(), "cust", "", nil, map[string]float64{"1M": 700}); err != nil {
		t.Fatalf("customer budget 700 covers the teams: %v", err)
	}
}

func TestOtherPeriodsAndStandaloneTeamsAreUnconstrained(t *testing.T) {
	h := newAllocationHandler()
	if err := h.checkCustomerBudgetAllocation(context.Background(), "cust", "", map[string]float64{"1d": 5000}, nil); err != nil {
		t.Fatalf("a daily team budget has no daily customer budget to fit: %v", err)
	}
	if err := h.checkCustomerBudgetAllocation(context.Background(), "", "", map[string]float64{"1M": 5000}, nil); err != nil {
		t.Fatalf("a team without a customer can have any budget: %v", err)
	}
}

func TestBUBudgetFitsCustomer(t *testing.T) {
	cust := "cust"
	store := &allocationStore{
		customer: &tables.TableCustomer{ID: cust, Budgets: monthly(100)},
		units: []tables.TableBusinessUnit{
			{ID: "bu1", CustomerID: &cust, ParsedBudget: buBudget(40)},
		},
	}
	h := &GovernanceHandler{configStore: store}
	if err := h.checkCustomerBUAllocation(context.Background(), cust, "", map[string]float64{"1M": 60}, nil); err != nil {
		t.Fatalf("BU 40+60 should fit customer 100: %v", err)
	}
	err := h.checkCustomerBUAllocation(context.Background(), cust, "", map[string]float64{"1M": 61}, nil)
	if err == nil || !strings.Contains(err.Error(), "available for this business unit") {
		t.Fatalf("expected BU over-allocation, got %v", err)
	}
}

func TestBUBudgetRejectsOverCustomerOnReconnect(t *testing.T) {
	cust := "cust"
	store := &allocationStore{
		customer: &tables.TableCustomer{ID: cust, Budgets: monthly(50)},
		units: []tables.TableBusinessUnit{
			{ID: "bu-big", ParsedBudget: buBudget(90)},
		},
	}
	h := &GovernanceHandler{configStore: store}
	err := h.checkCustomerBUAllocation(context.Background(), cust, "bu-big", map[string]float64{"1M": 90}, nil)
	if err == nil {
		t.Fatal("existing BU 90 must not reconnect under customer 50")
	}
	store.customer.Budgets = monthly(100)
	if err := h.checkCustomerBUAllocation(context.Background(), cust, "bu-big", map[string]float64{"1M": 90}, nil); err != nil {
		t.Fatalf("BU 90 should fit customer 100: %v", err)
	}
}

func TestCustomerBudgetCannotDropBelowBUs(t *testing.T) {
	cust := "cust"
	store := &allocationStore{
		customer: &tables.TableCustomer{ID: cust, Budgets: monthly(100)},
		units: []tables.TableBusinessUnit{
			{ID: "bu1", CustomerID: &cust, ParsedBudget: buBudget(40)},
			{ID: "bu2", CustomerID: &cust, ParsedBudget: buBudget(40)},
		},
	}
	h := &GovernanceHandler{configStore: store}
	if err := h.checkCustomerBUAllocation(context.Background(), cust, "", nil, map[string]float64{"1M": 79}); err == nil {
		t.Fatal("customer 79 is below allotted BUs 80")
	}
	if err := h.checkCustomerBUAllocation(context.Background(), cust, "", nil, map[string]float64{"1M": 80}); err != nil {
		t.Fatalf("customer 80 covers BUs: %v", err)
	}
}

func TestTeamsUnderBUAllocation(t *testing.T) {
	buID := "bu1"
	store := &allocationStore{
		units: []tables.TableBusinessUnit{
			{ID: buID, ParsedBudget: buBudget(80)},
		},
		teams: []tables.TableTeam{
			{ID: "t1", BusinessUnitID: &buID, Budgets: monthly(50)},
			{ID: "t2", BusinessUnitID: &buID, Budgets: monthly(30)},
		},
	}
	h := &GovernanceHandler{configStore: store}
	if err := h.checkTeamsUnderBU(context.Background(), buID, "t2", map[string]float64{"1M": 30}, nil); err != nil {
		t.Fatalf("50+30 fits BU 80: %v", err)
	}
	err := h.checkTeamsUnderBU(context.Background(), buID, "", map[string]float64{"1M": 1}, nil)
	if err == nil || !strings.Contains(err.Error(), "available for this team") {
		t.Fatalf("expected teams-under-BU reject, got %v", err)
	}
	if err := h.checkTeamsUnderBU(context.Background(), buID, "", nil, map[string]float64{"1M": 79}); err == nil {
		t.Fatal("BU 79 is below allotted teams 80")
	}
}

func TestAloneBUTeamsStillEnforced(t *testing.T) {
	buID := "alone-bu"
	store := &allocationStore{
		units: []tables.TableBusinessUnit{{ID: buID, ParsedBudget: buBudget(50)}},
		teams: []tables.TableTeam{
			{ID: "t1", BusinessUnitID: &buID, Budgets: monthly(40)},
		},
	}
	h := &GovernanceHandler{configStore: store}
	err := h.checkTeamsUnderBU(context.Background(), buID, "", map[string]float64{"1M": 20}, nil)
	if err == nil {
		t.Fatal("alone BU 50 cannot accept another team of 20 when 40 already allotted")
	}
}

func TestUsersUnderTeamAllocation(t *testing.T) {
	store := &allocationStore{
		teams: []tables.TableTeam{{ID: "team1", Budgets: monthly(50)}},
		users: map[string]*tables.TableUser{
			"u1": {ID: "u1", Budget: 10},
			"u2": {ID: "u2", Budget: 10},
			"u3": {ID: "u3", Budget: 10},
			"u4": {ID: "u4", Budget: 10},
			"u5": {ID: "u5", Budget: 10},
		},
		members: map[string][]tables.TableTeamMember{
			"team1": {
				{TeamID: "team1", UserID: "u1"},
				{TeamID: "team1", UserID: "u2"},
				{TeamID: "team1", UserID: "u3"},
				{TeamID: "team1", UserID: "u4"},
				{TeamID: "team1", UserID: "u5"},
			},
		},
	}
	h := &GovernanceHandler{configStore: store}
	if err := h.checkUsersUnderTeam(context.Background(), "team1", "", 0, nil, false); err != nil {
		t.Fatalf("5x10 users fit team 50: %v", err)
	}
	err := h.checkUsersUnderTeam(context.Background(), "team1", "u-new", 60, nil, true)
	if err == nil || !strings.Contains(err.Error(), "exceeds the team budget") {
		t.Fatalf("expected user 60 reject under team 50, got %v", err)
	}
	if err := h.checkUsersUnderTeam(context.Background(), "team1", "", 0, map[string]float64{"1M": 49}, false); err == nil {
		t.Fatal("team budget 49 is below allotted users 50")
	}
}

func TestBuLimitsFromMap(t *testing.T) {
	limits := buLimitsFromMap(map[string]any{"max_limit": 12.5, "reset_duration": "1d"})
	if limits["1d"] != 12.5 {
		t.Fatalf("got %#v", limits)
	}
	if buLimitsFromMap(nil) != nil {
		t.Fatal("empty budget should yield nil limits")
	}
}

// combinedCustomerStore: customer 1000/month with one BU (400) that holds team "inbu" (350),
// plus two direct teams (200 + 300). Allotted = 400 (BU) + 500 (direct teams) = 900.
func combinedCustomerStore() *allocationStore {
	cust, bu := "cust", "bu1"
	return &allocationStore{
		customer: &tables.TableCustomer{ID: cust, Budgets: monthly(1000)},
		units:    []tables.TableBusinessUnit{{ID: bu, CustomerID: &cust, ParsedBudget: buBudget(400), ParsedTeamIDs: []string{"inbu"}}},
		teams: []tables.TableTeam{
			{ID: "inbu", CustomerID: &cust, BusinessUnitID: &bu, Budgets: monthly(350)},
			{ID: "d1", CustomerID: &cust, Budgets: monthly(200)},
			{ID: "d2", CustomerID: &cust, Budgets: monthly(300)},
		},
	}
}

func TestCustomerAllotmentCountsBUsAndDirectTeamsOnce(t *testing.T) {
	h := &GovernanceHandler{configStore: combinedCustomerStore()}
	ctx := context.Background()
	// The team inside the BU is covered by the BU budget: it must not be counted twice.
	if err := h.checkCustomerBUAllocation(ctx, "cust", "", map[string]float64{"1M": 100}, nil); err != nil {
		t.Fatalf("400 BU + 500 teams + 100 new BU = 1000 should fit: %v", err)
	}
	if err := h.checkCustomerBUAllocation(ctx, "cust", "", map[string]float64{"1M": 101}, nil); err == nil {
		t.Fatal("a new BU of 101 pushes BUs + direct teams past the customer budget")
	}
	if err := h.checkCustomerBudgetAllocation(ctx, "cust", "", map[string]float64{"1M": 100}, nil); err != nil {
		t.Fatalf("a new direct team of 100 should fit: %v", err)
	}
	if err := h.checkCustomerBudgetAllocation(ctx, "cust", "", map[string]float64{"1M": 101}, nil); err == nil {
		t.Fatal("a new direct team of 101 pushes BUs + direct teams past the customer budget")
	}
	if err := h.checkCustomerBudgetAllocation(ctx, "cust", "", nil, map[string]float64{"1M": 899}); err == nil {
		t.Fatal("customer budget 899 is below the 900 already allotted")
	}
	if err := h.checkCustomerBudgetAllocation(ctx, "cust", "", nil, map[string]float64{"1M": 900}); err != nil {
		t.Fatalf("customer budget 900 covers BU + direct teams: %v", err)
	}
}

func TestBUWithoutOwnBudgetCountsItsTeams(t *testing.T) {
	store := combinedCustomerStore()
	store.units[0].ParsedBudget = nil // teams inside are no longer capped by the BU
	h := &GovernanceHandler{configStore: store}
	// 350 (team in BU) + 500 (direct) = 850 allotted.
	if err := h.checkCustomerBudgetAllocation(context.Background(), "cust", "", map[string]float64{"1M": 150}, nil); err != nil {
		t.Fatalf("850 + 150 = 1000 should fit: %v", err)
	}
	if err := h.checkCustomerBudgetAllocation(context.Background(), "cust", "", map[string]float64{"1M": 151}, nil); err == nil {
		t.Fatal("850 + 151 exceeds the customer budget")
	}
}

func TestMovedTeamIsNotDoubleCounted(t *testing.T) {
	h := &GovernanceHandler{configStore: combinedCustomerStore()}
	// Editing direct team d2 from 300 to 400 => 400 + 200 + 400 = 1000.
	if err := h.checkCustomerBudgetAllocation(context.Background(), "cust", "d2", map[string]float64{"1M": 400}, nil); err != nil {
		t.Fatalf("d2 raised to 400 fits exactly: %v", err)
	}
	if err := h.checkCustomerBudgetAllocation(context.Background(), "cust", "d2", map[string]float64{"1M": 401}, nil); err == nil {
		t.Fatal("d2 raised to 401 must be rejected")
	}
}
