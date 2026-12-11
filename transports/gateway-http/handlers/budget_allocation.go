package handlers

import (
	"context"
	"errors"
	"fmt"

	"github.com/gateway/gateway/framework/configstore"
	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
	"github.com/valyala/fasthttp"
	"gorm.io/gorm"
)

func budgetLimitsByPeriod(budgets []configstoreTables.TableBudget) map[string]float64 {
	limits := make(map[string]float64, len(budgets))
	for _, b := range budgets {
		limits[b.ResetDuration] += b.MaxLimit
	}
	return limits
}

func requestedLimitsByPeriod(budgets []CreateBudgetRequest) map[string]float64 {
	limits := make(map[string]float64, len(budgets))
	for _, b := range budgets {
		limits[b.ResetDuration] += b.MaxLimit
	}
	return limits
}

// buLimitsFromMap parses a BU ParsedBudget / JSON budget map into period→limit.
// BU budgets are a single max_limit + reset_duration (not a multi-budget slice).
func buLimitsFromMap(budget map[string]any) map[string]float64 {
	if len(budget) == 0 {
		return nil
	}
	rawMax, hasMax := budget["max_limit"]
	if !hasMax || rawMax == nil {
		return nil
	}
	maxLimit, ok := businessUnitNumber(rawMax)
	if !ok || maxLimit <= 0 {
		return nil
	}
	reset := "1M"
	if raw, has := budget["reset_duration"]; has && raw != nil {
		if s := fmt.Sprint(raw); s != "" && s != "<nil>" {
			reset = s
		}
	}
	return map[string]float64{reset: maxLimit}
}

func buLimitsFromBU(bu *configstoreTables.TableBusinessUnit) map[string]float64 {
	if bu == nil {
		return nil
	}
	return buLimitsFromMap(bu.ParsedBudget)
}

// checkCustomerBudgetAllocation rejects a change that would allot the customer's teams more, for
// any reset period, than the customer's own budget for that period. teamLimits replaces the stored
// budgets of teamID (pass teamID "" for a team being created); customerLimits, when non-nil,
// replaces the customer's stored budgets. Periods without a customer budget are unconstrained.
func (h *GovernanceHandler) checkCustomerBudgetAllocation(ctx context.Context, customerID, teamID string, teamLimits, customerLimits map[string]float64) error {
	return h.checkCustomerBudgetAllocationWithTx(ctx, nil, customerID, teamID, teamLimits, customerLimits)
}

func (h *GovernanceHandler) checkCustomerBudgetAllocationWithTx(ctx context.Context, tx *gorm.DB, customerID, teamID string, teamLimits, customerLimits map[string]float64) error {
	if h == nil || h.configStore == nil {
		return nil
	}
	return checkCustomerTeamBudgetAllocation(ctx, h.configStore, tx, customerID, teamID, teamLimits, customerLimits)
}

func checkCustomerTeamBudgetAllocation(ctx context.Context, store configstore.ConfigStore, tx *gorm.DB, customerID, teamID string, teamLimits, customerLimits map[string]float64) error {
	if customerID == "" || store == nil {
		return nil
	}
	if customerLimits == nil {
		limits, err := loadCustomerBudgetLimits(ctx, store, tx, customerID)
		if err != nil {
			return err
		}
		customerLimits = limits
	}
	if len(customerLimits) == 0 {
		return nil
	}
	// One combined figure: business units + teams that sit outside a unit. Checking teams and units
	// separately let their sum exceed the customer budget.
	allotted, err := customerAllottedByPeriod(ctx, store, tx, customerID, teamID, "")
	if err != nil {
		return err
	}
	for period, limit := range teamLimits {
		allotted[period] += limit
	}
	for period, customerLimit := range customerLimits {
		total := allotted[period]
		if total <= customerLimit+1e-9 {
			continue
		}
		if teamLimits == nil {
			return &badRequestError{err: fmt.Errorf(
				"teams under this customer already have $%.2f per %s allotted; the customer budget cannot be lower than that",
				total, period)}
		}
		thisTeamLimit := teamLimits[period]
		otherTeamsTotal := total - thisTeamLimit
		available := customerLimit - otherTeamsTotal
		if available < 0 {
			available = 0
		}
		return &badRequestError{err: fmt.Errorf(
			"team budgets under this customer would total $%.2f per %s, above the customer budget of $%.2f (available for this team: $%.2f)",
			total, period, customerLimit, available)}
	}
	return nil
}

// customerAllottedByPeriod returns how much of a customer's budget is already committed, per reset
// period, counting every downstream budget exactly once:
//
//   - a business unit counts its own budget; a unit without a budget for a period counts the budgets
//     of the teams inside it for that period (those teams are then not capped by the unit);
//   - a team inside one of the customer's units is covered by that unit and never counted again;
//   - a team that belongs to the customer directly (no unit) counts its own budget.
//
// excludeTeamID / excludeBUID leave out the entity being created or edited; callers add its new
// limits themselves.
func customerAllottedByPeriod(ctx context.Context, store configstore.ConfigStore, tx *gorm.DB, customerID, excludeTeamID, excludeBUID string) (map[string]float64, error) {
	allotted := make(map[string]float64)
	teams, err := loadTeamsForCustomer(ctx, store, tx, customerID)
	if err != nil {
		return nil, err
	}
	units, err := loadBusinessUnitsForCustomer(ctx, store, tx, customerID)
	if err != nil {
		return nil, err
	}

	unitOfTeam := make(map[string]string) // team id -> customer BU id
	for i := range units {
		for _, tid := range units[i].ParsedTeamIDs {
			if tid != "" {
				unitOfTeam[tid] = units[i].ID
			}
		}
	}
	// Teams linked to a unit through team.business_unit_id may carry no customer_id themselves.
	unitTeams := make(map[string][]configstoreTables.TableTeam)
	seenInUnit := make(map[string]bool)
	for i := range units {
		if units[i].ID == excludeBUID {
			continue
		}
		inUnit, err := loadTeamsForBusinessUnit(ctx, store, tx, units[i].ID)
		if err != nil {
			return nil, err
		}
		for _, t := range inUnit {
			if t.ID == excludeTeamID || seenInUnit[t.ID] {
				continue
			}
			seenInUnit[t.ID] = true
			unitTeams[units[i].ID] = append(unitTeams[units[i].ID], t)
		}
	}
	for _, t := range teams {
		if t.BusinessUnitID != nil && *t.BusinessUnitID != "" {
			unitOfTeam[t.ID] = *t.BusinessUnitID
		}
	}

	for i := range units {
		if units[i].ID == excludeBUID {
			continue
		}
		unitLimits := buLimitsFromBU(&units[i])
		for period, limit := range unitLimits {
			allotted[period] += limit
		}
		for _, t := range unitTeams[units[i].ID] {
			for period, limit := range budgetLimitsByPeriod(t.Budgets) {
				if _, capped := unitLimits[period]; !capped {
					allotted[period] += limit
				}
			}
		}
	}
	for _, t := range teams {
		if t.ID == excludeTeamID || seenInUnit[t.ID] {
			continue
		}
		if unitID, inUnit := unitOfTeam[t.ID]; inUnit && unitID != "" {
			covered := false
			for i := range units {
				if units[i].ID == unitID {
					covered = true
					break
				}
			}
			if covered {
				// Covered by its unit (or by the excluded unit, whose new limits the caller adds).
				if unitID != excludeBUID {
					unitLimits := buLimitsFromBU(unitByID(units, unitID))
					for period, limit := range budgetLimitsByPeriod(t.Budgets) {
						if _, capped := unitLimits[period]; !capped {
							allotted[period] += limit
						}
					}
				}
				continue
			}
		}
		for period, limit := range budgetLimitsByPeriod(t.Budgets) {
			allotted[period] += limit
		}
	}
	return allotted, nil
}

func unitByID(units []configstoreTables.TableBusinessUnit, id string) *configstoreTables.TableBusinessUnit {
	for i := range units {
		if units[i].ID == id {
			return &units[i]
		}
	}
	return nil
}

// checkCustomerBUAllocation ensures sum of BU budgets under a customer fits the customer budget.
// buLimits replaces the stored budget of buID ("" for a new BU). customerLimits, when non-nil,
// replaces the customer's stored budgets (used when lowering the customer).
func (h *GovernanceHandler) checkCustomerBUAllocation(ctx context.Context, customerID, buID string, buLimits, customerLimits map[string]float64) error {
	return h.checkCustomerBUAllocationWithTx(ctx, nil, customerID, buID, buLimits, customerLimits)
}

func (h *GovernanceHandler) checkCustomerBUAllocationWithTx(ctx context.Context, tx *gorm.DB, customerID, buID string, buLimits, customerLimits map[string]float64) error {
	if h == nil || h.configStore == nil {
		return nil
	}
	return checkCustomerBUBudgetAllocation(ctx, h.configStore, tx, customerID, buID, buLimits, customerLimits)
}

func checkCustomerBUBudgetAllocation(ctx context.Context, store configstore.ConfigStore, tx *gorm.DB, customerID, buID string, buLimits, customerLimits map[string]float64) error {
	if customerID == "" || store == nil {
		return nil
	}
	if customerLimits == nil {
		limits, err := loadCustomerBudgetLimits(ctx, store, tx, customerID)
		if err != nil {
			return err
		}
		customerLimits = limits
	}
	if len(customerLimits) == 0 {
		return nil
	}
	allotted, err := customerAllottedByPeriod(ctx, store, tx, customerID, "", buID)
	if err != nil {
		return err
	}
	for period, limit := range buLimits {
		allotted[period] += limit
	}
	for period, customerLimit := range customerLimits {
		total := allotted[period]
		if total <= customerLimit+1e-9 {
			continue
		}
		if buLimits == nil {
			return &badRequestError{err: fmt.Errorf(
				"business units under this customer already have $%.2f per %s allotted; the customer budget cannot be lower than that",
				total, period)}
		}
		thisBU := buLimits[period]
		otherTotal := total - thisBU
		available := customerLimit - otherTotal
		if available < 0 {
			available = 0
		}
		return &badRequestError{err: fmt.Errorf(
			"business unit budgets under this customer would total $%.2f per %s, above the customer budget of $%.2f (available for this business unit: $%.2f)",
			total, period, customerLimit, available)}
	}
	return nil
}

// checkTeamsUnderBU ensures sum of team budgets under a BU fits the BU budget.
// teamLimits replaces the stored budgets of teamID ("" for a new team). buLimits, when non-nil,
// replaces the BU's stored budget (used when lowering the BU).
func (h *GovernanceHandler) checkTeamsUnderBU(ctx context.Context, buID, teamID string, teamLimits, buLimits map[string]float64) error {
	return h.checkTeamsUnderBUWithTx(ctx, nil, buID, teamID, teamLimits, buLimits)
}

func (h *GovernanceHandler) checkTeamsUnderBUWithTx(ctx context.Context, tx *gorm.DB, buID, teamID string, teamLimits, buLimits map[string]float64) error {
	if h == nil || h.configStore == nil {
		return nil
	}
	return checkTeamsUnderBUBudget(ctx, h.configStore, tx, buID, teamID, teamLimits, buLimits)
}

func checkTeamsUnderBUBudget(ctx context.Context, store configstore.ConfigStore, tx *gorm.DB, buID, teamID string, teamLimits, buLimits map[string]float64) error {
	if buID == "" || store == nil {
		return nil
	}
	if buLimits == nil {
		bu, err := loadBusinessUnit(ctx, store, tx, buID)
		if err != nil {
			if errors.Is(err, configstore.ErrNotFound) || errors.Is(err, gorm.ErrRecordNotFound) {
				return nil
			}
			return err
		}
		buLimits = buLimitsFromBU(bu)
	}
	if len(buLimits) == 0 {
		return nil
	}
	teams, err := loadTeamsForBusinessUnit(ctx, store, tx, buID)
	if err != nil {
		return err
	}
	allotted := make(map[string]float64)
	for _, team := range teams {
		if teamID != "" && team.ID == teamID {
			continue
		}
		for period, limit := range budgetLimitsByPeriod(team.Budgets) {
			allotted[period] += limit
		}
	}
	for period, limit := range teamLimits {
		allotted[period] += limit
	}
	for period, buLimit := range buLimits {
		total := allotted[period]
		if total <= buLimit+1e-9 {
			continue
		}
		if teamLimits == nil {
			return &badRequestError{err: fmt.Errorf(
				"teams under this business unit already have $%.2f per %s allotted; the business unit budget cannot be lower than that",
				total, period)}
		}
		thisTeam := teamLimits[period]
		otherTotal := total - thisTeam
		available := buLimit - otherTotal
		if available < 0 {
			available = 0
		}
		return &badRequestError{err: fmt.Errorf(
			"team budgets under this business unit would total $%.2f per %s, above the business unit budget of $%.2f (available for this team: $%.2f)",
			total, period, buLimit, available)}
	}
	return nil
}

// teamBudgetCapForUsers picks one period+cap from team budgets for comparing flat user budgets.
// Prefers 1M when present; otherwise the sole period; otherwise the highest-limit period.
func teamBudgetCapForUsers(teamLimits map[string]float64) (period string, cap float64, ok bool) {
	if len(teamLimits) == 0 {
		return "", 0, false
	}
	if v, has := teamLimits["1M"]; has {
		return "1M", v, true
	}
	if len(teamLimits) == 1 {
		for p, v := range teamLimits {
			return p, v, true
		}
	}
	for p, v := range teamLimits {
		if !ok || v > cap {
			period, cap, ok = p, v, true
		}
	}
	return period, cap, ok
}

// checkUsersUnderTeam ensures sum of member user budgets fits the team budget cap.
// userBudget replaces the stored budget of userID ("" when only validating the team against
// existing members, e.g. lowering the team). When userID is set and userBudget is the new
// value for that user, other members keep their stored budgets.
func (h *GovernanceHandler) checkUsersUnderTeam(ctx context.Context, teamID, userID string, userBudget float64, teamLimits map[string]float64, includeUserBudget bool) error {
	if h == nil || h.configStore == nil {
		return nil
	}
	return checkUsersUnderTeamBudget(ctx, h.configStore, teamID, userID, userBudget, teamLimits, includeUserBudget)
}

func checkUsersUnderTeamBudget(ctx context.Context, store configstore.ConfigStore, teamID, userID string, userBudget float64, teamLimits map[string]float64, includeUserBudget bool) error {
	if teamID == "" || store == nil {
		return nil
	}
	if teamLimits == nil {
		team, err := store.GetTeam(ctx, teamID)
		if errors.Is(err, configstore.ErrNotFound) {
			return nil
		}
		if err != nil {
			return err
		}
		if team == nil {
			return nil
		}
		teamLimits = budgetLimitsByPeriod(team.Budgets)
	}
	period, cap, ok := teamBudgetCapForUsers(teamLimits)
	if !ok {
		return nil
	}
	reader := asTeamMemberReader(store)
	if reader == nil {
		return nil
	}
	members, err := reader.ListTeamMembers(ctx, teamID)
	if err != nil {
		return err
	}
	total := 0.0
	for _, m := range members {
		if userID != "" && m.UserID == userID {
			continue
		}
		u, uErr := store.GetUserByID(ctx, m.UserID)
		if uErr != nil || u == nil {
			continue
		}
		if u.Budget > 0 {
			total += u.Budget
		}
	}
	if includeUserBudget {
		if userBudget < 0 {
			userBudget = 0
		}
		total += userBudget
		if userBudget > cap+1e-9 {
			return &badRequestError{err: fmt.Errorf(
				"user budget $%.2f exceeds the team budget of $%.2f per %s (available for this user: $%.2f)",
				userBudget, cap, period, maxFloat(0, cap-(total-userBudget)))}
		}
	}
	if total <= cap+1e-9 {
		return nil
	}
	if includeUserBudget {
		available := cap - (total - userBudget)
		if available < 0 {
			available = 0
		}
		return &badRequestError{err: fmt.Errorf(
			"user budgets under this team would total $%.2f, above the team budget of $%.2f per %s (available for this user: $%.2f)",
			total, cap, period, available)}
	}
	return &badRequestError{err: fmt.Errorf(
		"users under this team already have $%.2f allotted; the team budget cannot be lower than that for %s (team budget: $%.2f)",
		total, period, cap)}
}

func maxFloat(a, b float64) float64 {
	if a > b {
		return a
	}
	return b
}

func loadCustomerBudgetLimits(ctx context.Context, store configstore.ConfigStore, tx *gorm.DB, customerID string) (map[string]float64, error) {
	if tx != nil {
		var customer configstoreTables.TableCustomer
		err := dbForUpdate(tx.WithContext(ctx)).Preload("Budgets").First(&customer, "id = ?", customerID).Error
		if errors.Is(err, gorm.ErrRecordNotFound) {
			return nil, nil
		}
		if err != nil {
			return nil, err
		}
		return budgetLimitsByPeriod(customer.Budgets), nil
	}
	customer, err := store.GetCustomer(ctx, customerID)
	if errors.Is(err, configstore.ErrNotFound) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return budgetLimitsByPeriod(customer.Budgets), nil
}

func loadTeamsForCustomer(ctx context.Context, store configstore.ConfigStore, tx *gorm.DB, customerID string) ([]configstoreTables.TableTeam, error) {
	if tx != nil {
		var teams []configstoreTables.TableTeam
		if err := dbForUpdate(tx.WithContext(ctx)).Preload("Budgets").Where("customer_id = ?", customerID).Find(&teams).Error; err != nil {
			return nil, err
		}
		return teams, nil
	}
	return store.GetTeams(ctx, customerID)
}

type businessUnitReader interface {
	ListBusinessUnits(ctx context.Context) ([]configstoreTables.TableBusinessUnit, error)
	GetBusinessUnit(ctx context.Context, id string) (*configstoreTables.TableBusinessUnit, error)
}

type teamMemberReader interface {
	ListTeamMembers(ctx context.Context, teamID string) ([]configstoreTables.TableTeamMember, error)
}

func asBusinessUnitReader(store configstore.ConfigStore) businessUnitReader {
	if ws, ok := configstore.AsWorkspaceStore(store); ok && ws != nil {
		return ws
	}
	if r, ok := store.(businessUnitReader); ok {
		return r
	}
	return nil
}

func asTeamMemberReader(store configstore.ConfigStore) teamMemberReader {
	if ws, ok := configstore.AsWorkspaceStore(store); ok && ws != nil {
		return ws
	}
	if r, ok := store.(teamMemberReader); ok {
		return r
	}
	return nil
}

func loadBusinessUnitsForCustomer(ctx context.Context, store configstore.ConfigStore, tx *gorm.DB, customerID string) ([]configstoreTables.TableBusinessUnit, error) {
	if tx != nil {
		var units []configstoreTables.TableBusinessUnit
		if err := dbForUpdate(tx.WithContext(ctx)).Where("customer_id = ?", customerID).Find(&units).Error; err != nil {
			return nil, err
		}
		return units, nil
	}
	reader := asBusinessUnitReader(store)
	if reader == nil {
		return nil, nil
	}
	all, err := reader.ListBusinessUnits(ctx)
	if err != nil {
		return nil, err
	}
	out := make([]configstoreTables.TableBusinessUnit, 0, len(all))
	for i := range all {
		if all[i].CustomerID != nil && *all[i].CustomerID == customerID {
			out = append(out, all[i])
		}
	}
	return out, nil
}

func loadBusinessUnit(ctx context.Context, store configstore.ConfigStore, tx *gorm.DB, buID string) (*configstoreTables.TableBusinessUnit, error) {
	if tx != nil {
		var bu configstoreTables.TableBusinessUnit
		err := dbForUpdate(tx.WithContext(ctx)).First(&bu, "id = ?", buID).Error
		if err != nil {
			return nil, err
		}
		return &bu, nil
	}
	reader := asBusinessUnitReader(store)
	if reader == nil {
		return nil, configstore.ErrNotFound
	}
	return reader.GetBusinessUnit(ctx, buID)
}

func loadTeamsForBusinessUnit(ctx context.Context, store configstore.ConfigStore, tx *gorm.DB, buID string) ([]configstoreTables.TableTeam, error) {
	if tx != nil {
		var teams []configstoreTables.TableTeam
		if err := dbForUpdate(tx.WithContext(ctx)).Preload("Budgets").Where("business_unit_id = ?", buID).Find(&teams).Error; err != nil {
			return nil, err
		}
		return teams, nil
	}
	all, err := store.GetTeams(ctx, "")
	if err != nil {
		return nil, err
	}
	out := make([]configstoreTables.TableTeam, 0)
	for i := range all {
		if all[i].BusinessUnitID != nil && *all[i].BusinessUnitID == buID {
			out = append(out, all[i])
		}
	}
	return out, nil
}

// conflictingCustomerTeam returns the name of another team under customerID that userID already
// belongs to, or "". A user belongs to one team per customer so customer-key usage bills one team.
func (h *GovernanceHandler) conflictingCustomerTeam(ctx context.Context, ws configstore.WorkspaceStore, userID, customerID, teamID string) (string, error) {
	if customerID == "" {
		return "", nil
	}
	links, err := ws.ListTeamsForUser(ctx, userID)
	if err != nil {
		return "", err
	}
	for _, link := range links {
		if link.TeamID == "" || link.TeamID == teamID {
			continue
		}
		other, err := h.configStore.GetTeam(ctx, link.TeamID)
		if err != nil || other == nil {
			continue
		}
		if other.CustomerID != nil && *other.CustomerID == customerID {
			return other.Name, nil
		}
	}
	return "", nil
}

func sendBudgetAllocationError(ctx *fasthttp.RequestCtx, err error) {
	var badReqErr *badRequestError
	if errors.As(err, &badReqErr) {
		SendError(ctx, 400, err.Error())
		return
	}
	logger.Error("failed to check budget allocation: %v", err)
	SendError(ctx, 500, "failed to check budget allocation")
}
