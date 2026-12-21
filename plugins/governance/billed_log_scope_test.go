package governance

import (
	"context"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
)

func TestStampBilledTeamMatchesChargedEntities(t *testing.T) {
	gs := &LocalGovernanceStore{}
	gs.teams.Store("team-a", &configstoreTables.TableTeam{ID: "team-a", Name: "Team A", CustomerID: strPtr("cust-bank")})
	gs.customers.Store("cust-bank", &configstoreTables.TableCustomer{ID: "cust-bank", Name: "Bank"})
	index := map[string][]buStamp{
		"team-a": {{ID: "bu-a", Name: "Unit A", CustomerID: strPtr("cust-bank")}},
	}
	gs.businessUnitsByTeam.Store(&index)

	stamp := func(vk *configstoreTables.TableVirtualKey) *schemas.GatewayContext {
		ctx := schemas.NewGatewayContext(context.Background(), time.Time{})
		ctx.SetValue(governanceUserTeamIDsContextKey, []string{"team-a"})
		ctx.SetValue(schemas.GatewayContextKeyGovernanceTeamID, "team-a")
		ctx.SetValue(schemas.GatewayContextKeyGovernanceTeamName, "Team A")
		ctx.SetValue(schemas.GatewayContextKeyGovernanceCustomerID, "cust-bank")
		ctx.SetValue(schemas.GatewayContextKeyGovernanceCustomerName, "Bank")
		ctx.SetValue(schemas.GatewayContextKeyGovernanceBusinessUnitID, "bu-a")
		ctx.SetValue(schemas.GatewayContextKeyGovernanceBusinessUnitName, "Unit A")
		gs.stampBilledTeam(ctx, vk)
		return ctx
	}
	label := func(ctx *schemas.GatewayContext, key schemas.GatewayContextKey) string {
		v, _ := ctx.Value(key).(string)
		return v
	}

	userVK := &configstoreTables.TableVirtualKey{ID: "vk-user"}
	ctx := stamp(userVK)
	if got := label(ctx, schemas.GatewayContextKeyGovernanceTeamID); got != "" {
		t.Fatalf("user-only team = %q, want empty", got)
	}
	if got := label(ctx, schemas.GatewayContextKeyGovernanceBusinessUnitID); got != "" {
		t.Fatalf("user-only business unit = %q, want empty", got)
	}
	if got := label(ctx, schemas.GatewayContextKeyGovernanceCustomerID); got != "" {
		t.Fatalf("user-only customer = %q, want empty", got)
	}

	teamVK := &configstoreTables.TableVirtualKey{ID: "vk-team", TeamID: strPtr("team-a")}
	ctx = stamp(teamVK)
	if got := label(ctx, schemas.GatewayContextKeyGovernanceTeamID); got != "team-a" {
		t.Fatalf("team-only team = %q, want team-a", got)
	}
	if got := label(ctx, schemas.GatewayContextKeyGovernanceBusinessUnitID); got != "" {
		t.Fatalf("team-only business unit = %q, want empty", got)
	}
	if got := label(ctx, schemas.GatewayContextKeyGovernanceCustomerID); got != "" {
		t.Fatalf("team-only customer = %q, want empty", got)
	}

	buVK := &configstoreTables.TableVirtualKey{ID: "vk-bu", BusinessUnitIDs: []string{"bu-a"}}
	ctx = stamp(buVK)
	if got := label(ctx, schemas.GatewayContextKeyGovernanceTeamID); got != "team-a" {
		t.Fatalf("business-unit key team = %q, want team-a", got)
	}
	if got := label(ctx, schemas.GatewayContextKeyGovernanceBusinessUnitID); got != "bu-a" {
		t.Fatalf("business-unit key unit = %q, want bu-a", got)
	}
	if got := label(ctx, schemas.GatewayContextKeyGovernanceCustomerID); got != "" {
		t.Fatalf("business-unit key customer = %q, want empty", got)
	}

	customerVK := &configstoreTables.TableVirtualKey{
		ID:        "vk-cust",
		Customers: []configstoreTables.TableCustomer{{ID: "cust-bank", Name: "Bank"}},
	}
	ctx = stamp(customerVK)
	if got := label(ctx, schemas.GatewayContextKeyGovernanceTeamID); got != "team-a" {
		t.Fatalf("customer key team = %q, want team-a", got)
	}
	if got := label(ctx, schemas.GatewayContextKeyGovernanceBusinessUnitID); got != "bu-a" {
		t.Fatalf("customer key unit = %q, want bu-a", got)
	}
	if got := label(ctx, schemas.GatewayContextKeyGovernanceCustomerID); got != "cust-bank" {
		t.Fatalf("customer key customer = %q, want cust-bank", got)
	}
}
