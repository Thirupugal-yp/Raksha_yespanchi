package handlers

import (
	"context"
	"fmt"
	"net/http"
	"strings"
	"sync"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"gorm.io/gorm"
)

// businessUnitWriteMu serializes read-modify-write of business unit rows (team lists,
// customer, budgets) in this process, so two admins editing at once cannot drop each
// other's change.
var businessUnitWriteMu sync.Mutex

// businessUnitLinkError carries the HTTP status a Team ↔ Business Unit link problem maps to.
type businessUnitLinkError struct {
	status int
	msg    string
}

func (e *businessUnitLinkError) Error() string { return e.msg }

func newBULinkError(status int, format string, args ...any) error {
	return &businessUnitLinkError{status: status, msg: fmt.Sprintf(format, args...)}
}

// businessUnitLinkStatus returns the HTTP status for err (500 for unknown errors).
func businessUnitLinkStatus(err error) (int, string) {
	if le, ok := err.(*businessUnitLinkError); ok {
		return le.status, le.msg
	}
	return http.StatusInternalServerError, err.Error()
}

func strPtrValue(p *string) string {
	if p == nil {
		return ""
	}
	return strings.TrimSpace(*p)
}

// teamBusinessUnitCustomerConflict returns a message when the team and the business unit
// belong to two different customers. A standalone team, or a BU without a customer, is fine.
func teamBusinessUnitCustomerConflict(teamName, teamCustomerID string, bu *tables.TableBusinessUnit) string {
	if bu == nil {
		return ""
	}
	buCustomer := strPtrValue(bu.CustomerID)
	if teamCustomerID == "" || buCustomer == "" || teamCustomerID == buCustomer {
		return ""
	}
	return fmt.Sprintf("Team %q belongs to a different customer than business unit %q. A team can only join a business unit of its own customer.", teamName, bu.Name)
}

func businessUnitHasTeam(bu *tables.TableBusinessUnit, teamID string) bool {
	if bu == nil {
		return false
	}
	for _, id := range bu.ParsedTeamIDs {
		if id == teamID {
			return true
		}
	}
	return false
}

func removeTeamID(ids []string, teamID string) []string {
	out := make([]string, 0, len(ids))
	for _, id := range ids {
		if id != teamID {
			out = append(out, id)
		}
	}
	return out
}

// setTeamBusinessUnitColumn mirrors the business unit's team list onto
// governance_teams.business_unit_id, so both places always name the same BU.
func setTeamBusinessUnitColumn(ctx context.Context, cs configstore.ConfigStore, teamID, buID string) error {
	if cs == nil || cs.DB() == nil || teamID == "" {
		return nil
	}
	var value any = gorm.Expr("NULL")
	if buID != "" {
		value = buID
	}
	return cs.DB().WithContext(ctx).Model(&tables.TableTeam{}).Where("id = ?", teamID).Update("business_unit_id", value).Error
}

// validateTeamBusinessUnitTarget checks that buID exists and fits the team's customer.
// It returns the business unit (nil when buID is empty).
func validateTeamBusinessUnitTarget(ctx context.Context, ws configstore.WorkspaceStore, teamName, teamCustomerID, buID string) (*tables.TableBusinessUnit, error) {
	if buID == "" {
		return nil, nil
	}
	if ws == nil {
		return nil, newBULinkError(http.StatusServiceUnavailable, "workspace store is not available")
	}
	bu, err := ws.GetBusinessUnit(ctx, buID)
	if isStoreNotFound(err) || (err == nil && bu == nil) {
		return nil, newBULinkError(http.StatusBadRequest, "Business unit %q not found", buID)
	}
	if err != nil {
		return nil, err
	}
	if msg := teamBusinessUnitCustomerConflict(teamName, teamCustomerID, bu); msg != "" {
		return nil, newBULinkError(http.StatusConflict, "%s", msg)
	}
	return bu, nil
}

// businessUnitsOfTeam returns every business unit whose team list holds teamID.
func businessUnitsOfTeam(ctx context.Context, ws configstore.WorkspaceStore, teamID string) ([]tables.TableBusinessUnit, error) {
	if ws == nil || teamID == "" {
		return nil, nil
	}
	rows, err := ws.ListBusinessUnits(ctx)
	if err != nil {
		return nil, err
	}
	var out []tables.TableBusinessUnit
	for i := range rows {
		if businessUnitHasTeam(&rows[i], teamID) {
			out = append(out, rows[i])
		}
	}
	return out, nil
}

// moveTeamToBusinessUnit makes buID the team's only business unit (empty buID: no BU).
// It updates the BU team lists and the team's business_unit_id column together, and
// returns the BUs the team left and whether it joined buID. Callers hold businessUnitWriteMu.
func moveTeamToBusinessUnit(ctx context.Context, ws configstore.WorkspaceStore, cs configstore.ConfigStore, teamID, buID string) (left []string, joined bool, err error) {
	if ws == nil {
		return nil, false, nil
	}
	rows, err := ws.ListBusinessUnits(ctx)
	if err != nil {
		return nil, false, err
	}
	found := buID == ""
	for i := range rows {
		if rows[i].ID == buID {
			found = true
		}
	}
	if !found {
		return nil, false, newBULinkError(http.StatusBadRequest, "Business unit %q not found", buID)
	}
	for i := range rows {
		row := &rows[i]
		if row.ID == buID {
			if !businessUnitHasTeam(row, teamID) {
				row.ParsedTeamIDs = append(row.ParsedTeamIDs, teamID)
				if err := ws.UpdateBusinessUnit(ctx, row); err != nil {
					return left, false, err
				}
				joined = true
			}
			continue
		}
		if businessUnitHasTeam(row, teamID) {
			row.ParsedTeamIDs = removeTeamID(row.ParsedTeamIDs, teamID)
			if err := ws.UpdateBusinessUnit(ctx, row); err != nil {
				return left, joined, err
			}
			left = append(left, row.ID)
		}
	}
	if err := setTeamBusinessUnitColumn(ctx, cs, teamID, buID); err != nil {
		return left, joined, err
	}
	return left, joined, nil
}
