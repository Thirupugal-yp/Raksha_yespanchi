package handlers

import (
	"encoding/json"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/google/uuid"
)

func TestMemberSkillScope_OnlyPromptAssignedSkills(t *testing.T) {
	store := newRegressionSQLiteStore(t)
	now := time.Now().UTC()
	mk := func(id, name string) {
		if err := store.DB().Create(&tables.TableSkill{
			ID: id, Name: name, Description: name, SkillMDBody: "body", LatestVersion: "1.0.0", CreatedAt: now, UpdatedAt: now,
		}).Error; err != nil {
			t.Fatal(err)
		}
		if err := store.DB().Create(&tables.TableSkillVersion{ID: "sv-" + id, SkillID: id, Version: "1.0.0", SkillMDBody: "body", CreatedAt: now}).Error; err != nil {
			t.Fatal(err)
		}
	}
	mk("skill-a", "alpha")
	mk("skill-b", "beta")

	member, tok := seedApprovedUserAndSession(t, store, "skill_member", "user", "")
	_, adminTok := seedApprovedUserAndSession(t, store, "skill_admin", "admin", "")
	promptID := "prompt-" + uuid.NewString()[:8]
	if err := store.CreatePrompt(nil, &tables.TablePrompt{ID: promptID, Name: "P", UserIDs: member.ID, CreatedAt: now, UpdatedAt: now}); err != nil {
		t.Fatal(err)
	}
	if err := store.CreatePromptVersion(nil, &tables.TablePromptVersion{
		PromptID: promptID, VersionNumber: 1, Provider: "openai", Model: "gpt-4o", IsLatest: true, CreatedAt: now,
		ModelParams: tables.ModelParams{"prompt_allowed_skills": []any{"skill-a"}},
	}); err != nil {
		t.Fatal(err)
	}

	h := NewSkillsHandler(store, nil)
	list := func(token string) (int, []string) {
		ctx := newRegHTTPCtx("GET", "/api/skills?limit=50", nil)
		ctx.SetUserValue(schemas.GatewayContextKeySessionToken, token)
		if token == adminTok {
			ctx.SetUserValue(schemas.IsLocalAdminContextKey, true)
		}
		h.listSkills(ctx)
		var body struct {
			Skills []struct {
				ID string `json:"id"`
			} `json:"skills"`
			Total int `json:"total"`
		}
		_ = json.Unmarshal(ctx.Response.Body(), &body)
		ids := make([]string, 0, len(body.Skills))
		for _, s := range body.Skills {
			ids = append(ids, s.ID)
		}
		if body.Total != len(ids) && token != adminTok {
			t.Fatalf("total must count only permitted skills: %d vs %d", body.Total, len(ids))
		}
		return ctx.Response.StatusCode(), ids
	}

	if _, ids := list(tok); len(ids) != 1 || ids[0] != "skill-a" {
		t.Fatalf("member must only see the prompt's skill, got %v", ids)
	}
	if _, ids := list(adminTok); len(ids) != 2 {
		t.Fatalf("admin keeps the full list, got %v", ids)
	}

	get := func(id string) int {
		ctx := newRegHTTPCtx("GET", "/api/skills/"+id, nil)
		ctx.SetUserValue(schemas.GatewayContextKeySessionToken, tok)
		ctx.SetUserValue("id", id)
		h.getSkill(ctx)
		return ctx.Response.StatusCode()
	}
	if code := get("skill-a"); code != 200 {
		t.Fatalf("assigned skill must be readable, got %d", code)
	}
	if code := get("skill-b"); code != 404 {
		t.Fatalf("unassigned skill must look missing, got %d", code)
	}
}
