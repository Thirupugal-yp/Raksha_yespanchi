package configstore

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"sync"
	"time"

	"github.com/gateway/gateway/framework/configstore/tables"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
)

const (
	WorkspaceSettingCluster      = "cluster"
	WorkspaceSettingLoadBalancer = "load_balancer"
	WorkspaceSettingSCIM         = "scim"
	WorkspaceSettingAudit        = "audit"
	// JSON array of system role names whose permissions an admin saved explicitly.
	// EnsureRBACRoles must not merge default permissions back into these roles.
	WorkspaceSettingRBACCustomizedRoles = "rbac_customized_roles"
	// JSON section grants for teams, customers and the "all teams" / "all customers" policies.
	WorkspaceSettingRBACScopeGrants = "rbac_scope_grants"
	// WorkspaceSettingPromptAutoCreateOptOut lists user IDs created with "auto create prompt" off.
	WorkspaceSettingPromptAutoCreateOptOut = "prompt_auto_create_opt_out"
	// WorkspaceSettingGuardrailsConfig stores the guardrails rules + providers JSON.
	WorkspaceSettingGuardrailsConfig = "guardrails_config"
	// WorkspaceSettingAccessProfileGrants stores pre-profile provider/MCP snapshots per VK.
	WorkspaceSettingAccessProfileGrants = "access_profile_grant_snapshots"
	// WorkspaceSettingAccessProfileLimits stores pre-profile budget/rate-limit values per VK.
	WorkspaceSettingAccessProfileLimits = "access_profile_limit_snapshots"
)

func (s *RDBConfigStore) customizedSystemRoles(ctx context.Context) map[string]bool {
	out := map[string]bool{}
	row, err := s.GetWorkspaceSetting(ctx, WorkspaceSettingRBACCustomizedRoles)
	if err != nil || row == nil || row.Data == "" {
		return out
	}
	var names []string
	if err := json.Unmarshal([]byte(row.Data), &names); err != nil {
		return out
	}
	for _, n := range names {
		out[n] = true
	}
	return out
}

// MarkRBACRoleCustomized stops EnsureRBACRoles from re-adding default
// permissions to a system role after an admin saved its permissions.
func MarkRBACRoleCustomized(ctx context.Context, store WorkspaceStore, roleName string) error {
	names := []string{}
	if row, err := store.GetWorkspaceSetting(ctx, WorkspaceSettingRBACCustomizedRoles); err == nil && row != nil && row.Data != "" {
		_ = json.Unmarshal([]byte(row.Data), &names)
	}
	for _, n := range names {
		if n == roleName {
			return nil
		}
	}
	names = append(names, roleName)
	encoded, err := json.Marshal(names)
	if err != nil {
		return err
	}
	return store.UpsertWorkspaceSetting(ctx, WorkspaceSettingRBACCustomizedRoles, string(encoded))
}

func WorkspaceSettingConnector(name string) string {
	return "connector:" + name
}

// AuditLogQuery filters persisted administrative mutations.
type AuditLogQuery struct {
	Search  string
	Action  string
	Outcome string
	Start   *time.Time
	End     *time.Time
	Limit   int
	Offset  int
}

// WorkspaceStore is the persistence surface for workspace features
// (access profiles, RBAC, circuit breaker, audit logs, and related pages).
// RDBConfigStore implements it. File-backed ConfigStore does not.
type WorkspaceStore interface {
	ListAccessProfiles(ctx context.Context) ([]tables.TableAccessProfile, error)
	GetAccessProfile(ctx context.Context, id uint) (*tables.TableAccessProfile, error)
	CreateAccessProfile(ctx context.Context, row *tables.TableAccessProfile) error
	UpdateAccessProfile(ctx context.Context, row *tables.TableAccessProfile) error
	DeleteAccessProfile(ctx context.Context, id uint) error

	ListRBACRoles(ctx context.Context) ([]tables.TableRBACRole, error)
	GetRBACRole(ctx context.Context, id uint) (*tables.TableRBACRole, error)
	CreateRBACRole(ctx context.Context, row *tables.TableRBACRole) error
	UpdateRBACRole(ctx context.Context, row *tables.TableRBACRole) error
	DeleteRBACRole(ctx context.Context, id uint) error
	EnsureRBACRoles(ctx context.Context) error

	ListBusinessUnits(ctx context.Context) ([]tables.TableBusinessUnit, error)
	GetBusinessUnit(ctx context.Context, id string) (*tables.TableBusinessUnit, error)
	CreateBusinessUnit(ctx context.Context, row *tables.TableBusinessUnit) error
	UpdateBusinessUnit(ctx context.Context, row *tables.TableBusinessUnit) error
	DeleteBusinessUnit(ctx context.Context, id string) error

	ListAlertChannels(ctx context.Context) ([]tables.TableAlertChannel, error)
	GetAlertChannel(ctx context.Context, id uint) (*tables.TableAlertChannel, error)
	CreateAlertChannel(ctx context.Context, row *tables.TableAlertChannel) error
	UpdateAlertChannel(ctx context.Context, row *tables.TableAlertChannel) error
	DeleteAlertChannel(ctx context.Context, id uint) error

	ListCircuitBreakerPolicies(ctx context.Context) ([]tables.TableCircuitBreakerPolicy, error)
	GetCircuitBreakerPolicy(ctx context.Context, name string) (*tables.TableCircuitBreakerPolicy, error)
	CreateCircuitBreakerPolicy(ctx context.Context, row *tables.TableCircuitBreakerPolicy) error
	UpdateCircuitBreakerPolicy(ctx context.Context, row *tables.TableCircuitBreakerPolicy) error
	DeleteCircuitBreakerPolicy(ctx context.Context, name string) error
	ListCircuitBreakerStates(ctx context.Context) ([]tables.TableCircuitBreakerState, error)
	UpsertCircuitBreakerState(ctx context.Context, row *tables.TableCircuitBreakerState) error
	DeleteCircuitBreakerState(ctx context.Context, policyName string) error

	ListGuardrailRules(ctx context.Context) ([]tables.TableGuardrailRule, error)
	ListGuardrailProviders(ctx context.Context) ([]tables.TableGuardrailProvider, error)
	ReplaceGuardrailEntities(ctx context.Context, blob GuardrailsBlob) error
	LoadGuardrailsBlobFromEntities(ctx context.Context) (GuardrailsBlob, bool, error)
	EnsureGuardrailEntitiesMigrated(ctx context.Context) error
	SyncGuardrailsBlob(ctx context.Context, blob GuardrailsBlob) error

	ListMCPToolGroups(ctx context.Context) ([]tables.TableMCPToolGroup, error)
	GetMCPToolGroup(ctx context.Context, id uint) (*tables.TableMCPToolGroup, error)
	CreateMCPToolGroup(ctx context.Context, row *tables.TableMCPToolGroup) error
	UpdateMCPToolGroup(ctx context.Context, row *tables.TableMCPToolGroup) error
	DeleteMCPToolGroup(ctx context.Context, id uint) error

	ListPromptDeployments(ctx context.Context, promptID string) ([]tables.TablePromptDeployment, error)
	GetPromptDeployment(ctx context.Context, id uint) (*tables.TablePromptDeployment, error)
	CreatePromptDeployment(ctx context.Context, row *tables.TablePromptDeployment) error
	UpdatePromptDeployment(ctx context.Context, row *tables.TablePromptDeployment) error
	DeletePromptDeployment(ctx context.Context, id uint) error

	ListVirtualKeyUsers(ctx context.Context, virtualKeyID string) ([]tables.TableVirtualKeyUser, error)
	SetVirtualKeyUser(ctx context.Context, virtualKeyID, userID string) error
	DeleteVirtualKeyUser(ctx context.Context, virtualKeyID string) error
	RemoveVirtualKeyUser(ctx context.Context, virtualKeyID, userID string) error
	ListVirtualKeysForUser(ctx context.Context, userID string) ([]tables.TableVirtualKeyUser, error)
	SetVirtualKeyUsers(ctx context.Context, virtualKeyID string, userIDs []string, tx ...*gorm.DB) error

	ListVirtualKeyTeams(ctx context.Context, virtualKeyID string) ([]tables.TableVirtualKeyTeam, error)
	SetVirtualKeyTeams(ctx context.Context, virtualKeyID string, teamIDs []string, tx ...*gorm.DB) error
	ListVirtualKeysForTeam(ctx context.Context, teamID string) ([]tables.TableVirtualKeyTeam, error)

	ListVirtualKeyCustomers(ctx context.Context, virtualKeyID string) ([]tables.TableVirtualKeyCustomer, error)
	SetVirtualKeyCustomers(ctx context.Context, virtualKeyID string, customerIDs []string, tx ...*gorm.DB) error
	ListVirtualKeysForCustomer(ctx context.Context, customerID string) ([]tables.TableVirtualKeyCustomer, error)

	ListVirtualKeyBusinessUnits(ctx context.Context, virtualKeyID string) ([]tables.TableVirtualKeyBusinessUnit, error)
	SetVirtualKeyBusinessUnits(ctx context.Context, virtualKeyID string, businessUnitIDs []string, tx ...*gorm.DB) error
	ListVirtualKeysForBusinessUnit(ctx context.Context, businessUnitID string) ([]tables.TableVirtualKeyBusinessUnit, error)

	ListTeamMembers(ctx context.Context, teamID string) ([]tables.TableTeamMember, error)
	AddTeamMember(ctx context.Context, teamID, userID string) error
	RemoveTeamMember(ctx context.Context, teamID, userID string) error
	ListTeamsForUser(ctx context.Context, userID string) ([]tables.TableTeamMember, error)

	GetWorkspaceSetting(ctx context.Context, key string) (*tables.TableWorkspaceSetting, error)
	UpsertWorkspaceSetting(ctx context.Context, key, data string) error
	DeleteWorkspaceSetting(ctx context.Context, key string) error

	ListAuditLogs(ctx context.Context, query AuditLogQuery) ([]tables.TableAuditLog, int64, error)
	CreateAuditLog(ctx context.Context, row *tables.TableAuditLog) error
	ClearAuditLogsInRange(ctx context.Context, since, until *time.Time) error
	DeleteAuditLogsByIDs(ctx context.Context, ids []uint) (int64, error)
}

// AsWorkspaceStore returns the workspace persistence layer when the config
// store is an RDB implementation.
func AsWorkspaceStore(store ConfigStore) (WorkspaceStore, bool) {
	if store == nil {
		return nil, false
	}
	ws, ok := store.(WorkspaceStore)
	return ws, ok
}

func (s *RDBConfigStore) ListAccessProfiles(ctx context.Context) ([]tables.TableAccessProfile, error) {
	var rows []tables.TableAccessProfile
	err := s.DB().WithContext(ctx).Order("id asc").Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) GetAccessProfile(ctx context.Context, id uint) (*tables.TableAccessProfile, error) {
	return firstByID[tables.TableAccessProfile](s.DB().WithContext(ctx), id)
}

func (s *RDBConfigStore) CreateAccessProfile(ctx context.Context, row *tables.TableAccessProfile) error {
	return s.DB().WithContext(ctx).Create(row).Error
}

func (s *RDBConfigStore) UpdateAccessProfile(ctx context.Context, row *tables.TableAccessProfile) error {
	return s.DB().WithContext(ctx).Save(row).Error
}

func (s *RDBConfigStore) DeleteAccessProfile(ctx context.Context, id uint) error {
	return deleteByID[tables.TableAccessProfile](s.DB().WithContext(ctx), id)
}

func (s *RDBConfigStore) ListRBACRoles(ctx context.Context) ([]tables.TableRBACRole, error) {
	var rows []tables.TableRBACRole
	err := s.DB().WithContext(ctx).Order("id asc").Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) GetRBACRole(ctx context.Context, id uint) (*tables.TableRBACRole, error) {
	return firstByID[tables.TableRBACRole](s.DB().WithContext(ctx), id)
}

func (s *RDBConfigStore) CreateRBACRole(ctx context.Context, row *tables.TableRBACRole) error {
	return s.DB().WithContext(ctx).Create(row).Error
}

func (s *RDBConfigStore) UpdateRBACRole(ctx context.Context, row *tables.TableRBACRole) error {
	return s.DB().WithContext(ctx).Save(row).Error
}

func (s *RDBConfigStore) DeleteRBACRole(ctx context.Context, id uint) error {
	return deleteByID[tables.TableRBACRole](s.DB().WithContext(ctx), id)
}

func (s *RDBConfigStore) EnsureRBACRoles(ctx context.Context) error {
	now := time.Now().UTC()
	allIDs := make([]uint, 0, len(RBACPermissions()))
	readIDs := make([]uint, 0)
	subAdminIDs := make([]uint, 0)
	for _, perm := range RBACPermissions() {
		allIDs = append(allIDs, perm.ID)
		// Built-in "user" role: View/Read on every resource so Workspace Access sections
		// (Users page / Roles & Permissions) can show in the sidebar and open read-only.
		// Mutations stay blocked — Create/Update/Delete are not granted here.
		if perm.Operation == "View" || perm.Operation == "Read" {
			readIDs = append(readIDs, perm.ID)
		}

		// Sub-Admin permissions (full control over workspace feature resources enabled via allowed_sections):
		switch perm.Resource {
		case "Dashboard", "Inference", "Observability", "MCPLogs", "Metrics":
			if perm.Operation == "View" || perm.Operation == "Read" {
				subAdminIDs = append(subAdminIDs, perm.ID)
			}
		case "Logs":
			// Browser AI (rules import, targets, agents, controls) is RBAC-gated as Logs.
			// Sub-admins need write ops so Guard Rules Import / CRUD works end-to-end.
			subAdminIDs = append(subAdminIDs, perm.ID)
		case "VirtualKeys", "PromptRepository", "SkillsRepository", "PromptDeploymentStrategy", "AccessProfiles":
			// Full control over virtual keys, prompts, skills, deployments, and access profiles
			subAdminIDs = append(subAdminIDs, perm.ID)
		case "Governance", "Teams", "Customers":
			// Full control over governance entities: budgets, teams, customers
			subAdminIDs = append(subAdminIDs, perm.ID)
		case "GuardrailsConfig", "GuardrailsProviders", "GuardrailRules":
			// Full control over guardrail rules and providers
			subAdminIDs = append(subAdminIDs, perm.ID)
		case "RoutingRules", "CircuitBreaker", "AdaptiveRouter":
			// Full control over model routing and circuit breakers
			subAdminIDs = append(subAdminIDs, perm.ID)
		case "MCPGateway", "MCPToolGroups":
			// Full control over MCP gateway and tool groups
			subAdminIDs = append(subAdminIDs, perm.ID)
		case "Users":
			// Can view, read, create, and update workspace users
			if perm.Operation == "View" || perm.Operation == "Read" || perm.Operation == "Create" || perm.Operation == "Update" {
				subAdminIDs = append(subAdminIDs, perm.ID)
			}
		case "AuditLogs":
			if perm.Operation == "View" || perm.Operation == "Read" || perm.Operation == "Download" {
				subAdminIDs = append(subAdminIDs, perm.ID)
			}
		case "ModelProvider":
			// View-only for model selection (cannot create, edit, or view master provider API keys)
			if perm.Operation == "View" || perm.Operation == "Read" {
				subAdminIDs = append(subAdminIDs, perm.ID)
			}
		default:
			// Full control for sub-admin on all other workspace feature resources
			subAdminIDs = append(subAdminIDs, perm.ID)
		}
	}

	var existing []tables.TableRBACRole
	_ = s.DB().WithContext(ctx).Find(&existing).Error
	hasAdmin := false
	hasSubAdmin := false
	hasUser := false
	for _, r := range existing {
		switch r.Name {
		case "admin":
			hasAdmin = true
		case "sub_admin":
			hasSubAdmin = true
		case "user":
			hasUser = true
		}
	}

	var toCreate []*tables.TableRBACRole
	if !hasAdmin {
		toCreate = append(toCreate, &tables.TableRBACRole{
			Name: "admin", Description: "Full workspace access", IsSystemRole: true,
			DAC: "all-data", ParsedPermissionIDs: allIDs, CreatedAt: now, UpdatedAt: now,
		})
	}
	if !hasSubAdmin {
		toCreate = append(toCreate, &tables.TableRBACRole{
			Name: "sub_admin", Description: "Workspace Manager - manages virtual keys, budgets, prompts, logs, and Browser AI without access to master provider keys or system settings", IsSystemRole: true,
			DAC: "all-data", ParsedPermissionIDs: subAdminIDs, CreatedAt: now, UpdatedAt: now,
		})
	}
	if !hasUser {
		toCreate = append(toCreate, &tables.TableRBACRole{
			Name: "user", Description: "Basic workspace access", IsSystemRole: true,
			DAC: "own-data", ParsedPermissionIDs: readIDs, CreatedAt: now, UpdatedAt: now,
		})
	}

	if len(toCreate) > 0 {
		if err := s.DB().WithContext(ctx).Create(toCreate).Error; err != nil {
			return err
		}
	}

	// Keep system role permission catalogs in sync (e.g. Browser AI write via Logs).
	// Merge required IDs into existing system roles without stripping custom extras.
	customized := s.customizedSystemRoles(ctx)
	for i := range existing {
		r := existing[i]
		var required []uint
		switch r.Name {
		case "admin":
			required = allIDs
		case "sub_admin":
			required = subAdminIDs
		case "user":
			required = readIDs
		default:
			continue
		}
		if r.Name != "admin" && customized[r.Name] {
			continue
		}
		merged := mergeUintUnique(r.ParsedPermissionIDs, required)
		if sameUintSlice(r.ParsedPermissionIDs, merged) {
			continue
		}
		r.ParsedPermissionIDs = merged
		r.UpdatedAt = now
		if err := s.DB().WithContext(ctx).Save(&r).Error; err != nil {
			return err
		}
	}
	return nil
}

func mergeUintUnique(base, add []uint) []uint {
	seen := make(map[uint]bool, len(base)+len(add))
	out := make([]uint, 0, len(base)+len(add))
	for _, v := range base {
		if seen[v] {
			continue
		}
		seen[v] = true
		out = append(out, v)
	}
	for _, v := range add {
		if seen[v] {
			continue
		}
		seen[v] = true
		out = append(out, v)
	}
	return out
}

func sameUintSlice(a, b []uint) bool {
	if len(a) != len(b) {
		return false
	}
	counts := make(map[uint]int, len(a))
	for _, v := range a {
		counts[v]++
	}
	for _, v := range b {
		counts[v]--
		if counts[v] < 0 {
			return false
		}
	}
	for _, c := range counts {
		if c != 0 {
			return false
		}
	}
	return true
}

func (s *RDBConfigStore) ListBusinessUnits(ctx context.Context) ([]tables.TableBusinessUnit, error) {
	var rows []tables.TableBusinessUnit
	err := s.DB().WithContext(ctx).Order("created_at desc").Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) GetBusinessUnit(ctx context.Context, id string) (*tables.TableBusinessUnit, error) {
	var row tables.TableBusinessUnit
	err := s.DB().WithContext(ctx).First(&row, "id = ?", id).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, err
	}
	return &row, nil
}

func (s *RDBConfigStore) CreateBusinessUnit(ctx context.Context, row *tables.TableBusinessUnit) error {
	return s.DB().WithContext(ctx).Create(row).Error
}

func (s *RDBConfigStore) UpdateBusinessUnit(ctx context.Context, row *tables.TableBusinessUnit) error {
	return s.DB().WithContext(ctx).Save(row).Error
}

func (s *RDBConfigStore) DeleteBusinessUnit(ctx context.Context, id string) error {
	return s.DB().WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		if tx.Migrator().HasTable(&tables.TableTeam{}) {
			if err := tx.Model(&tables.TableTeam{}).Where("business_unit_id = ?", id).Update("business_unit_id", nil).Error; err != nil {
				return fmt.Errorf("unlink teams from business unit: %w", err)
			}
		}
		if tx.Migrator().HasTable(&tables.TableVirtualKeyBusinessUnit{}) {
			if err := tx.Where("business_unit_id = ?", id).Delete(&tables.TableVirtualKeyBusinessUnit{}).Error; err != nil {
				return fmt.Errorf("unlink virtual keys from business unit: %w", err)
			}
		}
		res := tx.Where("id = ?", id).Delete(&tables.TableBusinessUnit{})
		if res.Error != nil {
			return res.Error
		}
		if res.RowsAffected == 0 {
			return ErrNotFound
		}
		return nil
	})
}

func (s *RDBConfigStore) ListAlertChannels(ctx context.Context) ([]tables.TableAlertChannel, error) {
	var rows []tables.TableAlertChannel
	err := s.DB().WithContext(ctx).Order("id asc").Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) GetAlertChannel(ctx context.Context, id uint) (*tables.TableAlertChannel, error) {
	return firstByID[tables.TableAlertChannel](s.DB().WithContext(ctx), id)
}

func (s *RDBConfigStore) CreateAlertChannel(ctx context.Context, row *tables.TableAlertChannel) error {
	return s.DB().WithContext(ctx).Create(row).Error
}

func (s *RDBConfigStore) UpdateAlertChannel(ctx context.Context, row *tables.TableAlertChannel) error {
	return s.DB().WithContext(ctx).Save(row).Error
}

func (s *RDBConfigStore) DeleteAlertChannel(ctx context.Context, id uint) error {
	return deleteByID[tables.TableAlertChannel](s.DB().WithContext(ctx), id)
}

func (s *RDBConfigStore) ListCircuitBreakerPolicies(ctx context.Context) ([]tables.TableCircuitBreakerPolicy, error) {
	var rows []tables.TableCircuitBreakerPolicy
	err := s.DB().WithContext(ctx).Order("name asc").Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) GetCircuitBreakerPolicy(ctx context.Context, name string) (*tables.TableCircuitBreakerPolicy, error) {
	var row tables.TableCircuitBreakerPolicy
	err := s.DB().WithContext(ctx).First(&row, "name = ?", name).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, err
	}
	return &row, nil
}

func (s *RDBConfigStore) CreateCircuitBreakerPolicy(ctx context.Context, row *tables.TableCircuitBreakerPolicy) error {
	return s.DB().WithContext(ctx).Create(row).Error
}

func (s *RDBConfigStore) UpdateCircuitBreakerPolicy(ctx context.Context, row *tables.TableCircuitBreakerPolicy) error {
	return s.DB().WithContext(ctx).Save(row).Error
}

func (s *RDBConfigStore) DeleteCircuitBreakerPolicy(ctx context.Context, name string) error {
	res := s.DB().WithContext(ctx).Where("name = ?", name).Delete(&tables.TableCircuitBreakerPolicy{})
	if res.Error != nil {
		return res.Error
	}
	if res.RowsAffected == 0 {
		return ErrNotFound
	}
	_ = s.DB().WithContext(ctx).Where("policy_name = ?", name).Delete(&tables.TableCircuitBreakerState{}).Error
	return nil
}

func (s *RDBConfigStore) ListCircuitBreakerStates(ctx context.Context) ([]tables.TableCircuitBreakerState, error) {
	var rows []tables.TableCircuitBreakerState
	err := s.DB().WithContext(ctx).Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) UpsertCircuitBreakerState(ctx context.Context, row *tables.TableCircuitBreakerState) error {
	if row == nil || strings.TrimSpace(row.PolicyName) == "" {
		return fmt.Errorf("circuit breaker state requires policy_name")
	}
	return s.DB().WithContext(ctx).Save(row).Error
}

func (s *RDBConfigStore) DeleteCircuitBreakerState(ctx context.Context, policyName string) error {
	return s.DB().WithContext(ctx).Where("policy_name = ?", policyName).Delete(&tables.TableCircuitBreakerState{}).Error
}

func (s *RDBConfigStore) ListMCPToolGroups(ctx context.Context) ([]tables.TableMCPToolGroup, error) {
	var rows []tables.TableMCPToolGroup
	err := s.DB().WithContext(ctx).Order("id asc").Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) GetMCPToolGroup(ctx context.Context, id uint) (*tables.TableMCPToolGroup, error) {
	return firstByID[tables.TableMCPToolGroup](s.DB().WithContext(ctx), id)
}

func (s *RDBConfigStore) CreateMCPToolGroup(ctx context.Context, row *tables.TableMCPToolGroup) error {
	return s.DB().WithContext(ctx).Create(row).Error
}

func (s *RDBConfigStore) UpdateMCPToolGroup(ctx context.Context, row *tables.TableMCPToolGroup) error {
	return s.DB().WithContext(ctx).Save(row).Error
}

func (s *RDBConfigStore) DeleteMCPToolGroup(ctx context.Context, id uint) error {
	return deleteByID[tables.TableMCPToolGroup](s.DB().WithContext(ctx), id)
}

func (s *RDBConfigStore) ListPromptDeployments(ctx context.Context, promptID string) ([]tables.TablePromptDeployment, error) {
	query := s.DB().WithContext(ctx).Order("id asc")
	if promptID != "" {
		query = query.Where("prompt_id = ?", promptID)
	}
	var rows []tables.TablePromptDeployment
	err := query.Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) GetPromptDeployment(ctx context.Context, id uint) (*tables.TablePromptDeployment, error) {
	return firstByID[tables.TablePromptDeployment](s.DB().WithContext(ctx), id)
}

func (s *RDBConfigStore) CreatePromptDeployment(ctx context.Context, row *tables.TablePromptDeployment) error {
	return s.DB().WithContext(ctx).Create(row).Error
}

func (s *RDBConfigStore) UpdatePromptDeployment(ctx context.Context, row *tables.TablePromptDeployment) error {
	return s.DB().WithContext(ctx).Save(row).Error
}

func (s *RDBConfigStore) DeletePromptDeployment(ctx context.Context, id uint) error {
	return deleteByID[tables.TablePromptDeployment](s.DB().WithContext(ctx), id)
}

func (s *RDBConfigStore) ensureVirtualKeyUsersTable(ctx context.Context) error {
	return s.ensureTableOnce("vk_users", func() error {
		db := s.DB().WithContext(ctx)
		if !db.Migrator().HasTable(&tables.TableVirtualKeyUser{}) {
			return db.AutoMigrate(&tables.TableVirtualKeyUser{})
		}
		// Drop old unique index on virtual_key_id alone if it exists so multiple users can share the same virtual key.
		for _, index := range []string{
			"virtual_key_id",
			"idx_governance_virtual_key_users_virtual_key_id",
			"uix_governance_virtual_key_users_virtual_key_id",
		} {
			if db.Migrator().HasIndex(&tables.TableVirtualKeyUser{}, index) {
				if err := db.Migrator().DropIndex(&tables.TableVirtualKeyUser{}, index); err != nil {
					return fmt.Errorf("drop obsolete virtual-key user index %s: %w", index, err)
				}
			}
		}
		return db.AutoMigrate(&tables.TableVirtualKeyUser{})
	})
}

func (s *RDBConfigStore) ListVirtualKeyUsers(ctx context.Context, virtualKeyID string) ([]tables.TableVirtualKeyUser, error) {
	if err := s.ensureVirtualKeyUsersTable(ctx); err != nil {
		return nil, err
	}
	var rows []tables.TableVirtualKeyUser
	err := s.DB().WithContext(ctx).Where("virtual_key_id = ?", virtualKeyID).Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) ListVirtualKeysForUser(ctx context.Context, userID string) ([]tables.TableVirtualKeyUser, error) {
	if err := s.ensureVirtualKeyUsersTable(ctx); err != nil {
		return nil, err
	}
	var rows []tables.TableVirtualKeyUser
	err := s.DB().WithContext(ctx).Where("user_id = ?", userID).Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) SetVirtualKeyUser(ctx context.Context, virtualKeyID, userID string) error {
	if err := s.ensureVirtualKeyUsersTable(ctx); err != nil {
		return err
	}
	now := time.Now().UTC()

	var existing tables.TableVirtualKeyUser
	err := s.DB().WithContext(ctx).Where("virtual_key_id = ? AND user_id = ?", virtualKeyID, userID).First(&existing).Error
	if err == nil {
		existing.UpdatedAt = now
		return s.DB().WithContext(ctx).Save(&existing).Error
	}
	if !errors.Is(err, gorm.ErrRecordNotFound) {
		return fmt.Errorf("look up virtual-key user assignment: %w", err)
	}
	return s.DB().WithContext(ctx).Create(&tables.TableVirtualKeyUser{
		VirtualKeyID: virtualKeyID,
		UserID:       userID,
		CreatedAt:    now,
		UpdatedAt:    now,
	}).Error
}

func (s *RDBConfigStore) DeleteVirtualKeyUser(ctx context.Context, virtualKeyID string) error {
	if err := s.ensureVirtualKeyUsersTable(ctx); err != nil {
		return err
	}
	return s.DB().WithContext(ctx).Where("virtual_key_id = ?", virtualKeyID).Delete(&tables.TableVirtualKeyUser{}).Error
}

func (s *RDBConfigStore) RemoveVirtualKeyUser(ctx context.Context, virtualKeyID, userID string) error {
	if err := s.ensureVirtualKeyUsersTable(ctx); err != nil {
		return err
	}
	return s.DB().WithContext(ctx).Where("virtual_key_id = ? AND user_id = ?", virtualKeyID, userID).Delete(&tables.TableVirtualKeyUser{}).Error
}

// SetVirtualKeyUsers replaces the VK's user links. See SetVirtualKeyTeams for tx.
func (s *RDBConfigStore) SetVirtualKeyUsers(ctx context.Context, virtualKeyID string, userIDs []string, tx ...*gorm.DB) error {
	if err := s.ensureVirtualKeyUsersTable(ctx); err != nil {
		return err
	}
	db := s.linkDB(ctx, tx)
	userIDs = uniqueNonEmpty(userIDs)

	if len(userIDs) == 0 {
		return db.Where("virtual_key_id = ?", virtualKeyID).Delete(&tables.TableVirtualKeyUser{}).Error
	}
	if err := db.Where("virtual_key_id = ? AND user_id NOT IN ?", virtualKeyID, userIDs).Delete(&tables.TableVirtualKeyUser{}).Error; err != nil {
		return err
	}
	now := time.Now().UTC()
	for _, uid := range userIDs {
		row := tables.TableVirtualKeyUser{VirtualKeyID: virtualKeyID, UserID: uid, CreatedAt: now, UpdatedAt: now}
		if err := db.Clauses(clause.OnConflict{DoNothing: true}).Create(&row).Error; err != nil {
			return fmt.Errorf("link virtual key %s to user %s: %w", virtualKeyID, uid, err)
		}
	}
	return nil
}

func (s *RDBConfigStore) ensureVirtualKeyTeamsTable(ctx context.Context) error {
	return s.ensureTableOnce("vk_teams", func() error {
		db := s.DB().WithContext(ctx)
		if !db.Migrator().HasTable(&tables.TableVirtualKeyTeam{}) {
			return db.AutoMigrate(&tables.TableVirtualKeyTeam{})
		}
		return nil
	})
}

func (s *RDBConfigStore) ListVirtualKeyTeams(ctx context.Context, virtualKeyID string) ([]tables.TableVirtualKeyTeam, error) {
	if err := s.ensureVirtualKeyTeamsTable(ctx); err != nil {
		return nil, err
	}
	var rows []tables.TableVirtualKeyTeam
	err := s.DB().WithContext(ctx).Where("virtual_key_id = ?", virtualKeyID).Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) ListVirtualKeysForTeam(ctx context.Context, teamID string) ([]tables.TableVirtualKeyTeam, error) {
	if err := s.ensureVirtualKeyTeamsTable(ctx); err != nil {
		return nil, err
	}
	var rows []tables.TableVirtualKeyTeam
	err := s.DB().WithContext(ctx).Where("team_id = ?", teamID).Find(&rows).Error
	return rows, err
}

// SetVirtualKeyTeams replaces the VK's team links. Pass the caller's transaction when the VK
// row is created/locked in that transaction: a separate connection cannot see (or would block
// on) the uncommitted VK row referenced by the join table's foreign key.
func (s *RDBConfigStore) SetVirtualKeyTeams(ctx context.Context, virtualKeyID string, teamIDs []string, tx ...*gorm.DB) error {
	if err := s.ensureVirtualKeyTeamsTable(ctx); err != nil {
		return err
	}
	db := s.linkDB(ctx, tx)
	teamIDs = uniqueNonEmpty(teamIDs)

	if len(teamIDs) == 0 {
		return db.Where("virtual_key_id = ?", virtualKeyID).Delete(&tables.TableVirtualKeyTeam{}).Error
	}
	if err := db.Where("virtual_key_id = ? AND team_id NOT IN ?", virtualKeyID, teamIDs).Delete(&tables.TableVirtualKeyTeam{}).Error; err != nil {
		return err
	}
	now := time.Now().UTC()
	for _, tid := range teamIDs {
		row := tables.TableVirtualKeyTeam{VirtualKeyID: virtualKeyID, TeamID: tid, CreatedAt: now, UpdatedAt: now}
		if err := db.Clauses(clause.OnConflict{DoNothing: true}).Create(&row).Error; err != nil {
			return fmt.Errorf("link virtual key %s to team %s: %w", virtualKeyID, tid, err)
		}
	}
	return nil
}

func (s *RDBConfigStore) ensureVirtualKeyBusinessUnitsTable(ctx context.Context) error {
	return s.ensureTableOnce("vk_business_units", func() error {
		db := s.DB().WithContext(ctx)
		if !db.Migrator().HasTable(&tables.TableVirtualKeyBusinessUnit{}) {
			return db.AutoMigrate(&tables.TableVirtualKeyBusinessUnit{})
		}
		return nil
	})
}

// EnsureWorkspaceTables ensures all workspace and governance join tables exist in the database.
func (s *RDBConfigStore) EnsureWorkspaceTables(ctx context.Context) error {
	return s.ensureTableOnce("all_workspace_models", func() error {
		db := s.DB().WithContext(ctx)
		for _, model := range tables.WorkspaceModels() {
			if !db.Migrator().HasTable(model) {
				if err := db.AutoMigrate(model); err != nil {
					return fmt.Errorf("ensure workspace table for %T: %w", model, err)
				}
			}
		}
		return nil
	})
}

func (s *RDBConfigStore) ListVirtualKeyBusinessUnits(ctx context.Context, virtualKeyID string) ([]tables.TableVirtualKeyBusinessUnit, error) {
	if err := s.ensureVirtualKeyBusinessUnitsTable(ctx); err != nil {
		return nil, err
	}
	var rows []tables.TableVirtualKeyBusinessUnit
	err := s.DB().WithContext(ctx).Where("virtual_key_id = ?", virtualKeyID).Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) ListVirtualKeysForBusinessUnit(ctx context.Context, businessUnitID string) ([]tables.TableVirtualKeyBusinessUnit, error) {
	if err := s.ensureVirtualKeyBusinessUnitsTable(ctx); err != nil {
		return nil, err
	}
	var rows []tables.TableVirtualKeyBusinessUnit
	err := s.DB().WithContext(ctx).Where("business_unit_id = ?", businessUnitID).Find(&rows).Error
	return rows, err
}

// SetVirtualKeyBusinessUnits replaces the VK's business-unit links. See SetVirtualKeyTeams for tx.
func (s *RDBConfigStore) SetVirtualKeyBusinessUnits(ctx context.Context, virtualKeyID string, businessUnitIDs []string, tx ...*gorm.DB) error {
	if err := s.ensureVirtualKeyBusinessUnitsTable(ctx); err != nil {
		return err
	}
	db := s.linkDB(ctx, tx)
	businessUnitIDs = uniqueNonEmpty(businessUnitIDs)
	if len(businessUnitIDs) == 0 {
		return db.Where("virtual_key_id = ?", virtualKeyID).Delete(&tables.TableVirtualKeyBusinessUnit{}).Error
	}
	if err := db.Where("virtual_key_id = ? AND business_unit_id NOT IN ?", virtualKeyID, businessUnitIDs).Delete(&tables.TableVirtualKeyBusinessUnit{}).Error; err != nil {
		return err
	}
	now := time.Now().UTC()
	for _, id := range businessUnitIDs {
		row := tables.TableVirtualKeyBusinessUnit{VirtualKeyID: virtualKeyID, BusinessUnitID: id, CreatedAt: now, UpdatedAt: now}
		if err := db.Clauses(clause.OnConflict{DoNothing: true}).Create(&row).Error; err != nil {
			return fmt.Errorf("link virtual key %s to business unit %s: %w", virtualKeyID, id, err)
		}
	}
	return nil
}

func (s *RDBConfigStore) linkDB(ctx context.Context, tx []*gorm.DB) *gorm.DB {
	if len(tx) > 0 && tx[0] != nil {
		return tx[0].WithContext(ctx)
	}
	return s.DB().WithContext(ctx)
}

func uniqueNonEmpty(ids []string) []string {
	out := make([]string, 0, len(ids))
	seen := make(map[string]bool, len(ids))
	for _, id := range ids {
		if id == "" || seen[id] {
			continue
		}
		seen[id] = true
		out = append(out, id)
	}
	return out
}

// tableEnsured runs fn once per store and table name; the join tables are created by
// migrations, so this only guards older databases without paying DDL cost per request.
var tableEnsured sync.Map

type tableEnsureState struct {
	mu    sync.Mutex
	ready bool
}

func (s *RDBConfigStore) ensureTableOnce(name string, fn func() error) error {
	key := fmt.Sprintf("%p/%s", s, name)
	stateValue, _ := tableEnsured.LoadOrStore(key, &tableEnsureState{})
	state := stateValue.(*tableEnsureState)
	state.mu.Lock()
	defer state.mu.Unlock()
	if state.ready {
		return nil
	}
	if err := fn(); err != nil {
		return err
	}
	state.ready = true
	return nil
}

func (s *RDBConfigStore) ensureVirtualKeyCustomersTable(ctx context.Context) error {
	return s.ensureTableOnce("vk_customers", func() error {
		db := s.DB().WithContext(ctx)
		if !db.Migrator().HasTable(&tables.TableVirtualKeyCustomer{}) {
			return db.AutoMigrate(&tables.TableVirtualKeyCustomer{})
		}
		return nil
	})
}

func (s *RDBConfigStore) ListVirtualKeyCustomers(ctx context.Context, virtualKeyID string) ([]tables.TableVirtualKeyCustomer, error) {
	if err := s.ensureVirtualKeyCustomersTable(ctx); err != nil {
		return nil, err
	}
	var rows []tables.TableVirtualKeyCustomer
	err := s.DB().WithContext(ctx).Where("virtual_key_id = ?", virtualKeyID).Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) ListVirtualKeysForCustomer(ctx context.Context, customerID string) ([]tables.TableVirtualKeyCustomer, error) {
	if err := s.ensureVirtualKeyCustomersTable(ctx); err != nil {
		return nil, err
	}
	var rows []tables.TableVirtualKeyCustomer
	err := s.DB().WithContext(ctx).Where("customer_id = ?", customerID).Find(&rows).Error
	return rows, err
}

// SetVirtualKeyCustomers replaces the VK's customer links. See SetVirtualKeyTeams for tx.
func (s *RDBConfigStore) SetVirtualKeyCustomers(ctx context.Context, virtualKeyID string, customerIDs []string, tx ...*gorm.DB) error {
	if err := s.ensureVirtualKeyCustomersTable(ctx); err != nil {
		return err
	}
	db := s.linkDB(ctx, tx)
	customerIDs = uniqueNonEmpty(customerIDs)

	if len(customerIDs) == 0 {
		return db.Where("virtual_key_id = ?", virtualKeyID).Delete(&tables.TableVirtualKeyCustomer{}).Error
	}
	if err := db.Where("virtual_key_id = ? AND customer_id NOT IN ?", virtualKeyID, customerIDs).Delete(&tables.TableVirtualKeyCustomer{}).Error; err != nil {
		return err
	}
	now := time.Now().UTC()
	for _, cid := range customerIDs {
		row := tables.TableVirtualKeyCustomer{VirtualKeyID: virtualKeyID, CustomerID: cid, CreatedAt: now, UpdatedAt: now}
		if err := db.Clauses(clause.OnConflict{DoNothing: true}).Create(&row).Error; err != nil {
			return fmt.Errorf("link virtual key %s to customer %s: %w", virtualKeyID, cid, err)
		}
	}
	return nil
}

func (s *RDBConfigStore) ensureTeamMembersTable(ctx context.Context) error {
	db := s.DB().WithContext(ctx)
	if db.Migrator().HasTable(&tables.TableTeamMember{}) {
		return nil
	}
	if err := db.AutoMigrate(&tables.TableTeamMember{}); err != nil {
		return fmt.Errorf("ensure governance_team_members table: %w", err)
	}
	return nil
}

func (s *RDBConfigStore) ListTeamMembers(ctx context.Context, teamID string) ([]tables.TableTeamMember, error) {
	if err := s.ensureTeamMembersTable(ctx); err != nil {
		return nil, err
	}
	var rows []tables.TableTeamMember
	err := s.DB().WithContext(ctx).Where("team_id = ?", teamID).Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) ListTeamsForUser(ctx context.Context, userID string) ([]tables.TableTeamMember, error) {
	if err := s.ensureTeamMembersTable(ctx); err != nil {
		return nil, err
	}
	var rows []tables.TableTeamMember
	err := s.DB().WithContext(ctx).Where("user_id = ?", userID).Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) AddTeamMember(ctx context.Context, teamID, userID string) error {
	if err := s.ensureTeamMembersTable(ctx); err != nil {
		return err
	}
	// Check and insert under one lock so two parallel adds of the same user to different
	// teams cannot both pass the "only one team" check in this process.
	teamMembershipMu.Lock()
	defer teamMembershipMu.Unlock()
	now := time.Now().UTC()
	db := s.DB().WithContext(ctx)
	var existing tables.TableTeamMember
	err := db.Where("team_id = ? AND user_id = ?", teamID, userID).First(&existing).Error
	if err == nil {
		return nil // already a member of this team
	}
	if !errors.Is(err, gorm.ErrRecordNotFound) {
		return err
	}
	// Strict Rule: A user can belong to only ONE team across the entire organization.
	var other tables.TableTeamMember
	err = db.Where("user_id = ? AND team_id <> ?", userID, teamID).First(&other).Error
	if err == nil {
		return fmt.Errorf("user %s is already assigned to team %s: %w", userID, other.TeamID, ErrUserAlreadyInTeam)
	}
	if !errors.Is(err, gorm.ErrRecordNotFound) {
		return err
	}
	if err := db.Clauses(clause.OnConflict{DoNothing: true}).Create(&tables.TableTeamMember{
		TeamID:    teamID,
		UserID:    userID,
		CreatedAt: now,
		UpdatedAt: now,
	}).Error; err != nil {
		return err
	}
	// Another gateway node may have added the same user to a different team at the same
	// moment. If so, undo this insert so the user never ends up in two teams.
	var count int64
	if err := db.Model(&tables.TableTeamMember{}).Where("user_id = ?", userID).Count(&count).Error; err != nil {
		return err
	}
	if count > 1 {
		if err := db.Where("team_id = ? AND user_id = ?", teamID, userID).Delete(&tables.TableTeamMember{}).Error; err != nil {
			return err
		}
		return fmt.Errorf("user %s was added to another team at the same time: %w", userID, ErrUserAlreadyInTeam)
	}
	return nil
}

// teamMembershipMu serializes AddTeamMember so its one-team check cannot race in-process.
var teamMembershipMu sync.Mutex

func (s *RDBConfigStore) RemoveTeamMember(ctx context.Context, teamID, userID string) error {
	if err := s.ensureTeamMembersTable(ctx); err != nil {
		return err
	}
	return s.DB().WithContext(ctx).Where("team_id = ? AND user_id = ?", teamID, userID).Delete(&tables.TableTeamMember{}).Error
}

func (s *RDBConfigStore) GetWorkspaceSetting(ctx context.Context, key string) (*tables.TableWorkspaceSetting, error) {
	var row tables.TableWorkspaceSetting
	err := s.DB().WithContext(ctx).First(&row, "key = ?", key).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, err
	}
	return &row, nil
}

func (s *RDBConfigStore) UpsertWorkspaceSetting(ctx context.Context, key, data string) error {
	row := tables.TableWorkspaceSetting{Key: key, Data: data, UpdatedAt: time.Now().UTC()}
	return s.DB().WithContext(ctx).Clauses(clause.OnConflict{
		Columns:   []clause.Column{{Name: "key"}},
		DoUpdates: clause.AssignmentColumns([]string{"data", "updated_at"}),
	}).Create(&row).Error
}

func (s *RDBConfigStore) DeleteWorkspaceSetting(ctx context.Context, key string) error {
	res := s.DB().WithContext(ctx).Where("key = ?", key).Delete(&tables.TableWorkspaceSetting{})
	if res.Error != nil {
		return res.Error
	}
	if res.RowsAffected == 0 {
		return ErrNotFound
	}
	return nil
}

func (s *RDBConfigStore) ListAuditLogs(ctx context.Context, query AuditLogQuery) ([]tables.TableAuditLog, int64, error) {
	db := s.DB().WithContext(ctx).Model(&tables.TableAuditLog{})
	if query.Search != "" {
		like := "%" + query.Search + "%"
		db = db.Where("LOWER(initiator) LIKE LOWER(?) OR LOWER(target) LIKE LOWER(?) OR LOWER(path) LIKE LOWER(?) OR LOWER(ip) LIKE LOWER(?)", like, like, like, like)
	}
	if query.Action != "" {
		db = db.Where("action = ?", query.Action)
	}
	if query.Outcome != "" {
		db = db.Where("outcome = ?", query.Outcome)
	}
	if query.Start != nil {
		db = db.Where("created_at >= ?", *query.Start)
	}
	if query.End != nil {
		db = db.Where("created_at <= ?", *query.End)
	}
	var total int64
	if err := db.Count(&total).Error; err != nil {
		return nil, 0, err
	}
	limit := query.Limit
	if limit <= 0 {
		limit = 50
	} else if limit > 500 {
		limit = 500
	}
	var rows []tables.TableAuditLog
	err := db.Order("created_at desc, id desc").Limit(limit).Offset(query.Offset).Find(&rows).Error
	return rows, total, err
}

func (s *RDBConfigStore) CreateAuditLog(ctx context.Context, row *tables.TableAuditLog) error {
	return s.DB().WithContext(ctx).Create(row).Error
}

func (s *RDBConfigStore) ClearAuditLogsInRange(ctx context.Context, since, until *time.Time) error {
	db := s.DB().WithContext(ctx)
	if since == nil && until == nil {
		return db.Session(&gorm.Session{AllowGlobalUpdate: true}).Delete(&tables.TableAuditLog{}).Error
	}
	if since != nil && until != nil {
		return db.Where("created_at >= ? AND created_at <= ?", *since, *until).Delete(&tables.TableAuditLog{}).Error
	}
	if since != nil {
		return db.Where("created_at >= ?", *since).Delete(&tables.TableAuditLog{}).Error
	}
	return db.Where("created_at <= ?", *until).Delete(&tables.TableAuditLog{}).Error
}

func (s *RDBConfigStore) DeleteAuditLogsByIDs(ctx context.Context, ids []uint) (int64, error) {
	if len(ids) == 0 {
		return 0, nil
	}
	res := s.DB().WithContext(ctx).Where("id IN ?", ids).Delete(&tables.TableAuditLog{})
	return res.RowsAffected, res.Error
}

func firstByID[T any](db *gorm.DB, id uint) (*T, error) {
	var row T
	err := db.First(&row, id).Error
	if errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, err
	}
	return &row, nil
}

func deleteByID[T any](db *gorm.DB, id uint) error {
	var row T
	res := db.Delete(&row, id)
	if res.Error != nil {
		return res.Error
	}
	if res.RowsAffected == 0 {
		return ErrNotFound
	}
	return nil
}

// RBACPermission is a catalog entry. Permissions are code-declared, not stored.
type RBACPermission struct {
	ID        uint   `json:"id"`
	Resource  string `json:"resource"`
	Operation string `json:"operation"`
}

// RBACResourceNames is the workspace resource catalog.
var RBACResourceNames = []string{
	// Core & legacy resources (preserved at indices 0-31 for 100% backward compatibility)
	"GuardrailsConfig", "GuardrailsProviders", "GuardrailRules", "UserProvisioning", "Cluster",
	"Settings", "Users", "Logs", "Observability", "Dashboard", "VirtualKeys", "ModelProvider",
	"Plugins", "MCPGateway", "MCPToolGroups", "MCPLogs", "AdaptiveRouter", "AuditLogs",
	"Customers", "Teams", "RBAC", "Governance", "RoutingRules", "PromptRepository",
	"PromptDeploymentStrategy", "SkillsRepository", "AccessProfiles", "APIKeys",
	"Inference", "Metrics", "FeatureFlags", "CircuitBreaker",

	// Observability sub-features
	"LogsSettings",
	"AlertChannels",

	// Browser AI sub-features
	"BrowserAIOverview", "BrowserAITargets", "BrowserAIRules", "BrowserAILogs",
	"BrowserAISearchLogs", "BrowserAISetup", "BrowserAISettings", "BrowserAIAgents", "BrowserAIInsights",

	// Models sub-features
	"ModelCatalog", "BudgetsLimits", "ComplexityRouter", "PricingOverrides", "ModelSettings",

	// MCP Gateway sub-features
	"MCPCatalog", "MCPLibrary", "MCPAuthSessions", "MCPOAuthGrants", "MCPSettings",

	// Governance sub-features
	"BusinessUnits",

	// Adaptive Routing sub-features
	"AdaptiveRoutingDashboard", "AdaptiveRoutingSettings",

	// Settings sub-features
	"ClientSettings", "Compatibility", "Caching", "Security", "PerformanceTuning",
	"Proxy",
}

// RBACOperationNames is the workspace operation catalog.
var RBACOperationNames = []string{"Read", "View", "Create", "Update", "Delete", "Download"}

// RBACPermissions returns the full cartesian catalog of resource x operation.
func RBACPermissions() []RBACPermission {
	perms := make([]RBACPermission, 0, len(RBACResourceNames)*len(RBACOperationNames))
	var id uint = 1
	for _, resource := range RBACResourceNames {
		for _, operation := range RBACOperationNames {
			perms = append(perms, RBACPermission{ID: id, Resource: resource, Operation: operation})
			id++
		}
	}
	return perms
}
