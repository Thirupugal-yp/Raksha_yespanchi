package handlers

import (
	"context"
	"strings"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/valyala/fasthttp"
)

// memberSkillScope limits what a plain Prompt Repository member can read from /api/skills.
//
// Skills are attached to prompts by an admin (prompt_allowed_skills). A member who was not granted
// the Skills Repository section may therefore only see the skills assigned to prompts they can
// open. Returns restricted=false for admins, API-key callers and roles with the Skills Repository
// section. Any failure to resolve the caller fails closed (restricted with no skills).
func memberSkillScope(ctx *fasthttp.RequestCtx, store configstore.ConfigStore) (refs []string, restricted bool) {
	if !isMemberDashboardSession(ctx) {
		return nil, false
	}
	if store == nil {
		return nil, true
	}
	bg := context.Background()
	token, _ := ctx.UserValue(schemas.GatewayContextKeySessionToken).(string)
	session, err := store.GetSession(bg, token)
	if err != nil || session == nil {
		return nil, true
	}
	dbUser, err := store.GetUserByUsername(bg, session.Username)
	if err != nil || dbUser == nil {
		return nil, true
	}
	for _, section := range strings.Split(effectiveAllowedSections(bg, store, dbUser), ",") {
		if strings.EqualFold(strings.TrimSpace(section), "skills-repository") {
			return nil, false
		}
	}
	prompts, err := store.GetPrompts(bg, nil)
	if err != nil {
		return nil, true
	}
	for i := range prompts {
		p := &prompts[i]
		if p.LatestVersion == nil || !userCanAccessPrompt(bg, store, dbUser, p) {
			continue
		}
		list, configured := promptSkillScopeForParams(p.LatestVersion.ModelParams)
		if !configured {
			continue
		}
		for _, ref := range list {
			if ref == "*" {
				return nil, false
			}
			refs = append(refs, ref)
		}
	}
	return refs, true
}

func skillInMemberScope(ctx context.Context, store configstore.ConfigStore, refs []string, skill *tables.TableSkill) bool {
	if skill == nil {
		return false
	}
	return promptAllowsValue(refs, skill.ID) || promptAllowsValue(refs, skill.Name)
}
