package handlers

import (
	"context"
	"encoding/json"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
)

// vkTestEnv builds a small governance tree directly in the DB so resolver tests do not
// depend on any HTTP handler.
type vkTestEnv struct {
	t     *testing.T
	store configstore.ConfigStore
	now   time.Time
}

func newVKTestEnv(t *testing.T) *vkTestEnv {
	t.Helper()
	return &vkTestEnv{t: t, store: newRegressionSQLiteStore(t), now: time.Now().UTC()}
}

func (e *vkTestEnv) customer(id string) {
	e.t.Helper()
	if err := e.store.DB().Create(&tables.TableCustomer{ID: id, Name: "cust-" + id}).Error; err != nil {
		e.t.Fatalf("create customer %s: %v", id, err)
	}
}

func (e *vkTestEnv) bu(id string, customerID string, teamIDs ...string) {
	e.t.Helper()
	bu := &tables.TableBusinessUnit{ID: id, Name: "bu-" + id, ParsedTeamIDs: teamIDs, CreatedAt: e.now, UpdatedAt: e.now}
	if customerID != "" {
		bu.CustomerID = &customerID
	}
	if err := e.store.DB().Create(bu).Error; err != nil {
		e.t.Fatalf("create bu %s: %v", id, err)
	}
}

func (e *vkTestEnv) team(id, customerID, buID string) {
	e.t.Helper()
	team := &tables.TableTeam{ID: id, Name: "team-" + id}
	if customerID != "" {
		team.CustomerID = &customerID
	}
	if buID != "" {
		team.BusinessUnitID = &buID
	}
	if err := e.store.DB().Create(team).Error; err != nil {
		e.t.Fatalf("create team %s: %v", id, err)
	}
}

func (e *vkTestEnv) member(teamID, userID string) {
	e.t.Helper()
	if err := e.store.DB().Create(&tables.TableTeamMember{TeamID: teamID, UserID: userID, CreatedAt: e.now, UpdatedAt: e.now}).Error; err != nil {
		e.t.Fatalf("add member %s/%s: %v", teamID, userID, err)
	}
}

func (e *vkTestEnv) user(name string) *tables.TableUser {
	e.t.Helper()
	u, _ := seedApprovedUserAndSession(e.t, e.store, name, "user", "")
	return u
}

func (e *vkTestEnv) vk(id string) {
	e.t.Helper()
	active := true
	vk := &tables.TableVirtualKey{
		ID: id, Name: "vk-" + id, Value: *schemas.NewSecretVar("sk-uf-" + id + "-secretvalue"),
		IsActive: &active, CreatedAt: e.now, UpdatedAt: e.now,
	}
	if err := e.store.CreateVirtualKey(context.Background(), vk); err != nil {
		e.t.Fatalf("create vk %s: %v", id, err)
	}
}

func (e *vkTestEnv) assign(table any) {
	e.t.Helper()
	if err := e.store.DB().Create(table).Error; err != nil {
		e.t.Fatalf("assign: %v", err)
	}
}

func (e *vkTestEnv) allowed(userID string) map[string]string {
	e.t.Helper()
	got, err := ResolveAllowedVirtualKeySourcesForUser(context.Background(), e.store, userID)
	if err != nil {
		e.t.Fatalf("resolve: %v", err)
	}
	return got
}

func assertReach(t *testing.T, got map[string]string, want map[string]string) {
	t.Helper()
	if len(got) != len(want) {
		gb, _ := json.Marshal(got)
		wb, _ := json.Marshal(want)
		t.Fatalf("reach mismatch: got %s want %s", gb, wb)
	}
	for id, src := range want {
		if got[id] != src {
			gb, _ := json.Marshal(got)
			wb, _ := json.Marshal(want)
			t.Fatalf("reach mismatch for %s: got %s want %s", id, gb, wb)
		}
	}
}

func TestResolveVKReach_UserTeamCustomerAndStandalone(t *testing.T) {
	e := newVKTestEnv(t)
	e.customer("c1")
	e.team("t-cust", "c1", "")
	e.team("t-solo", "", "")
	alice := e.user("alice")
	bob := e.user("bob")
	carol := e.user("carol")
	e.member("t-cust", alice.ID)
	e.member("t-solo", bob.ID)

	for _, id := range []string{"vk-user", "vk-team", "vk-cust", "vk-solo-team", "vk-none"} {
		e.vk(id)
	}
	e.assign(&tables.TableVirtualKeyUser{VirtualKeyID: "vk-user", UserID: alice.ID, CreatedAt: e.now, UpdatedAt: e.now})
	e.assign(&tables.TableVirtualKeyTeam{VirtualKeyID: "vk-team", TeamID: "t-cust", CreatedAt: e.now, UpdatedAt: e.now})
	e.assign(&tables.TableVirtualKeyCustomer{VirtualKeyID: "vk-cust", CustomerID: "c1", CreatedAt: e.now, UpdatedAt: e.now})
	e.assign(&tables.TableVirtualKeyTeam{VirtualKeyID: "vk-solo-team", TeamID: "t-solo", CreatedAt: e.now, UpdatedAt: e.now})

	assertReach(t, e.allowed(alice.ID), map[string]string{"vk-user": VKReachUser, "vk-team": VKReachTeam, "vk-cust": VKReachCustomer})
	assertReach(t, e.allowed(bob.ID), map[string]string{"vk-solo-team": VKReachTeam})
	assertReach(t, e.allowed(carol.ID), map[string]string{})
}

func TestResolveVKReach_BusinessUnitBothMembershipSources(t *testing.T) {
	e := newVKTestEnv(t)
	e.customer("c1")
	// Team A is linked ONLY through bu.team_ids; team B ONLY through team.business_unit_id.
	e.bu("bu1", "c1", "tA")
	e.team("tA", "", "")
	e.team("tB", "", "bu1")
	alice := e.user("alice")
	bob := e.user("bob")
	e.member("tA", alice.ID)
	e.member("tB", bob.ID)
	e.vk("vk-bu")
	e.vk("vk-cust")
	e.assign(&tables.TableVirtualKeyBusinessUnit{VirtualKeyID: "vk-bu", BusinessUnitID: "bu1", CreatedAt: e.now, UpdatedAt: e.now})
	e.assign(&tables.TableVirtualKeyCustomer{VirtualKeyID: "vk-cust", CustomerID: "c1", CreatedAt: e.now, UpdatedAt: e.now})

	want := map[string]string{"vk-bu": VKReachBusinessUnit, "vk-cust": VKReachCustomer}
	assertReach(t, e.allowed(alice.ID), want)
	assertReach(t, e.allowed(bob.ID), want)
}

func TestResolveVKReach_StandaloneBusinessUnitAndMultiTeamUnion(t *testing.T) {
	e := newVKTestEnv(t)
	e.team("t1", "", "")
	e.team("t2", "", "")
	e.bu("buSolo", "", "t1")
	alice := e.user("alice")
	e.member("t1", alice.ID)
	e.member("t2", alice.ID)
	e.vk("vk-bu")
	e.vk("vk-t2")
	e.assign(&tables.TableVirtualKeyBusinessUnit{VirtualKeyID: "vk-bu", BusinessUnitID: "buSolo", CreatedAt: e.now, UpdatedAt: e.now})
	e.assign(&tables.TableVirtualKeyTeam{VirtualKeyID: "vk-t2", TeamID: "t2", CreatedAt: e.now, UpdatedAt: e.now})

	assertReach(t, e.allowed(alice.ID), map[string]string{"vk-bu": VKReachBusinessUnit, "vk-t2": VKReachTeam})
}

func TestResolveVKReach_MembershipRemovalRevokesAccess(t *testing.T) {
	e := newVKTestEnv(t)
	e.team("t1", "", "")
	alice := e.user("alice")
	e.member("t1", alice.ID)
	e.vk("vk-t1")
	e.assign(&tables.TableVirtualKeyTeam{VirtualKeyID: "vk-t1", TeamID: "t1", CreatedAt: e.now, UpdatedAt: e.now})
	assertReach(t, e.allowed(alice.ID), map[string]string{"vk-t1": VKReachTeam})

	if err := e.store.DB().Where("team_id = ? AND user_id = ?", "t1", alice.ID).Delete(&tables.TableTeamMember{}).Error; err != nil {
		t.Fatalf("remove member: %v", err)
	}
	assertReach(t, e.allowed(alice.ID), map[string]string{})
}

func TestResolveVKReach_MostSpecificSourceWins(t *testing.T) {
	e := newVKTestEnv(t)
	e.customer("c1")
	e.team("t1", "c1", "")
	alice := e.user("alice")
	e.member("t1", alice.ID)
	e.vk("vk-both")
	e.assign(&tables.TableVirtualKeyCustomer{VirtualKeyID: "vk-both", CustomerID: "c1", CreatedAt: e.now, UpdatedAt: e.now})
	e.assign(&tables.TableVirtualKeyUser{VirtualKeyID: "vk-both", UserID: alice.ID, CreatedAt: e.now, UpdatedAt: e.now})
	assertReach(t, e.allowed(alice.ID), map[string]string{"vk-both": VKReachUser})
}
