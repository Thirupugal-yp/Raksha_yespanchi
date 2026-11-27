package handlers

import (
	"strings"

	"github.com/gateway/gateway/framework/logstore"
	"github.com/valyala/fasthttp"
)

// expandScopeFilterIDs widens user-scope admin filters so UUID selections also
// match legacy rows that stored email/username in scope_id.
func (h *BrowserAIHandler) expandScopeFilterIDs(ctx *fasthttp.RequestCtx, scopeType string, ids []string) []string {
	cleaned := make([]string, 0, len(ids))
	for _, id := range ids {
		id = strings.TrimSpace(id)
		if id == "" || id == "," {
			continue
		}
		cleaned = append(cleaned, id)
	}
	st, _ := logstore.NormalizeGovernanceScope(scopeType, "x")
	if st != logstore.ScopeUser || h == nil || h.configStore == nil || len(cleaned) == 0 {
		return cleaned
	}
	reqCtx := safeCtx(ctx)
	return logstore.ExpandUserScopeFilterIDs(cleaned, func(id string) (string, string) {
		u, err := h.configStore.GetUserByID(reqCtx, id)
		if err != nil || u == nil {
			if byEmail, e2 := h.configStore.GetUserByEmail(reqCtx, id); e2 == nil && byEmail != nil {
				return byEmail.Email, byEmail.Username
			}
			return "", ""
		}
		return u.Email, u.Username
	})
}