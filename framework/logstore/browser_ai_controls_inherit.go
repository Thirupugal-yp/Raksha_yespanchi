package logstore

import (
	"context"
	"encoding/json"
	"fmt"
	"sort"
	"strings"
	"time"
)

// Browser Settings inheritance
//
// Common holds the full default settings for everyone. A Customer / BU / Team /
// User row stores ONLY the fields the admin changed at that scope
// (OverriddenFields). Everything else is read live from Common, so a later
// change on Common still reaches every user who has not overridden that field.
//
// Agent resolution: Common → Customer → BU → Team → User, each layer applying
// only its overridden fields (most specific wins per field).

// controlsMetaFields are never treated as overridable settings.
var controlsMetaFields = map[string]bool{
	"id":                true,
	"scope_type":        true,
	"scope_id":          true,
	"scope_label":       true,
	"overridden_fields": true,
	"updated_at":        true,
}

// ParseOverriddenFields splits the stored comma list into clean, unique keys.
func ParseOverriddenFields(raw string) []string {
	if strings.TrimSpace(raw) == "" {
		return nil
	}
	seen := map[string]bool{}
	out := make([]string, 0, 8)
	for _, part := range strings.Split(raw, ",") {
		k := strings.TrimSpace(part)
		if k == "" || controlsMetaFields[k] || seen[k] {
			continue
		}
		seen[k] = true
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

func joinOverriddenFields(fields []string) string {
	return strings.Join(ParseOverriddenFields(strings.Join(fields, ",")), ",")
}

func controlsToMap(c *BrowserControlSettings) (map[string]any, error) {
	b, err := json.Marshal(c)
	if err != nil {
		return nil, err
	}
	out := map[string]any{}
	if err := json.Unmarshal(b, &out); err != nil {
		return nil, err
	}
	return out, nil
}

// applyControlOverrides copies only `fields` from src onto dst.
func applyControlOverrides(dst, src *BrowserControlSettings, fields []string) error {
	if dst == nil || src == nil || len(fields) == 0 {
		return nil
	}
	dstMap, err := controlsToMap(dst)
	if err != nil {
		return err
	}
	srcMap, err := controlsToMap(src)
	if err != nil {
		return err
	}
	for _, f := range fields {
		if controlsMetaFields[f] {
			continue
		}
		if v, ok := srcMap[f]; ok {
			dstMap[f] = v
		}
	}
	b, err := json.Marshal(dstMap)
	if err != nil {
		return err
	}
	var merged BrowserControlSettings
	if err := json.Unmarshal(b, &merged); err != nil {
		return err
	}
	*dst = merged
	return nil
}

// diffControlFields lists setting fields whose value differs between a and b.
func diffControlFields(a, b *BrowserControlSettings) []string {
	am, errA := controlsToMap(a)
	bm, errB := controlsToMap(b)
	if errA != nil || errB != nil {
		return nil
	}
	out := make([]string, 0, 4)
	for k, av := range am {
		if controlsMetaFields[k] {
			continue
		}
		bv, ok := bm[k]
		if !ok {
			continue
		}
		aj, _ := json.Marshal(av)
		bj, _ := json.Marshal(bv)
		if string(aj) != string(bj) {
			out = append(out, k)
		}
	}
	sort.Strings(out)
	return out
}

func fillControlDefaults(ctrl *BrowserControlSettings) {
	if ctrl == nil {
		return
	}
	normalizeAgentControlSettings(ctrl)
	fillControlMessageDefaults(ctrl)
}

// fillControlMessageDefaults sets the block text for controls whose message is
// generic. File type and corporate messages stay empty so clients build the
// specific text (file names, allowed types, approved domains).
func fillControlMessageDefaults(ctrl *BrowserControlSettings) {
	if ctrl.ClipboardBlockMessage == "" {
		ctrl.ClipboardBlockMessage = "Clipboard copy-paste into AI tools is restricted by corporate security policy."
	}
	if ctrl.DragDropBlockMessage == "" {
		ctrl.DragDropBlockMessage = "File drag and drop is restricted by corporate security policy."
	}
	if ctrl.DownloadBlockMessage == "" {
		ctrl.DownloadBlockMessage = "Downloading files, artifacts, and exports from this AI tool is restricted by corporate security policy."
	}
	if ctrl.ScreenshotBlockMessage == "" {
		ctrl.ScreenshotBlockMessage = "Screenshots and screen capture of this AI tool are restricted by corporate security policy."
	}
	if ctrl.UploadWarning == "" {
		ctrl.UploadWarning = "File uploads and attachments to this AI platform are blocked by corporate policy."
	}
}

// scopedOverrideFields returns the fields a scoped row overrides. Rows written
// before per-field tracking (OverriddenFields empty) were full snapshots of
// Common: they are migrated once to "fields that differ from Common now", and a
// row with no real difference is removed so the scope inherits Common again.
func (m *BrowserAIManager) scopedOverrideFields(ctx context.Context, row *BrowserControlSettings, common *BrowserControlSettings) []string {
	if row == nil {
		return nil
	}
	if fields := ParseOverriddenFields(row.OverriddenFields); len(fields) > 0 {
		return fields
	}
	if common == nil {
		return nil
	}
	fields := diffControlFields(row, common)
	db := m.GetDB()
	if db != nil && row.ID != "" && row.ID != BrowserControlSettingsID {
		if len(fields) == 0 {
			_ = db.WithContext(ctx).Where("id = ?", row.ID).Delete(&BrowserControlSettings{}).Error
		} else {
			joined := joinOverriddenFields(fields)
			_ = db.WithContext(ctx).Model(&BrowserControlSettings{}).Where("id = ?", row.ID).
				Update("overridden_fields", joined).Error
			row.OverriddenFields = joined
		}
	}
	return fields
}

// effectiveControlsForScope is what the admin sees on a Customer / BU / Team /
// User view: Common + that scope's own overrides. Never creates a row, so just
// opening a scope in the UI no longer freezes a copy of Common.
func (m *BrowserAIManager) effectiveControlsForScope(ctx context.Context, st, sid, scopeLabel string) (*BrowserControlSettings, error) {
	common, err := m.GetControlsForScope(ctx, ScopeCommon, "", "Common")
	if err != nil || common == nil {
		return common, err
	}
	eff := *common
	eff.ID = ControlsIDForScope(st, sid)
	eff.ScopeType = st
	eff.ScopeID = sid
	eff.ScopeLabel = strings.TrimSpace(scopeLabel)
	eff.OverriddenFields = ""

	db := m.GetDB()
	if db == nil {
		return &eff, nil
	}
	var rows []BrowserControlSettings
	if err := db.WithContext(ctx).Where("id = ?", eff.ID).Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return &eff, nil
	}
	row := rows[0]
	fields := m.scopedOverrideFields(ctx, &row, common)
	if len(fields) == 0 {
		return &eff, nil
	}
	if err := applyControlOverrides(&eff, &row, fields); err != nil {
		return nil, err
	}
	eff.ID = row.ID
	eff.ScopeType = st
	eff.ScopeID = sid
	if strings.TrimSpace(row.ScopeLabel) != "" {
		eff.ScopeLabel = row.ScopeLabel
	}
	eff.OverriddenFields = joinOverriddenFields(fields)
	if row.UpdatedAt.After(eff.UpdatedAt) {
		eff.UpdatedAt = row.UpdatedAt
	}
	fillControlDefaults(&eff)
	return &eff, nil
}

// ResetControlsForScope drops overrides on a non-Common scope so it inherits
// Common again. fields empty → reset every field (row deleted).
func (m *BrowserAIManager) ResetControlsForScope(ctx context.Context, scopeType, scopeID, scopeLabel string, fields []string) (*BrowserControlSettings, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	m.ensureGovernanceScopeColumns(ctx)
	st, sid := NormalizeGovernanceScope(scopeType, scopeID)
	if st == ScopeCommon {
		return nil, fmt.Errorf("common settings cannot be reset to themselves")
	}
	id := ControlsIDForScope(st, sid)
	var found []BrowserControlSettings
	if err := db.WithContext(ctx).Where("id = ?", id).Limit(1).Find(&found).Error; err == nil && len(found) > 0 {
		row := found[0]
		common, _ := m.GetControlsForScope(ctx, ScopeCommon, "", "Common")
		current := m.scopedOverrideFields(ctx, &row, common)
		drop := map[string]bool{}
		for _, f := range ParseOverriddenFields(strings.Join(fields, ",")) {
			drop[f] = true
		}
		keep := make([]string, 0, len(current))
		if len(drop) > 0 {
			for _, f := range current {
				if !drop[f] {
					keep = append(keep, f)
				}
			}
		}
		if len(keep) == 0 {
			if err := db.WithContext(ctx).Where("id = ?", id).Delete(&BrowserControlSettings{}).Error; err != nil {
				return nil, err
			}
		} else if err := db.WithContext(ctx).Model(&BrowserControlSettings{}).Where("id = ?", id).
			Updates(map[string]any{"overridden_fields": joinOverriddenFields(keep), "updated_at": time.Now()}).Error; err != nil {
			return nil, err
		}
	}
	return m.effectiveControlsForScope(ctx, st, sid, scopeLabel)
}

// resolveControlsForAgent layers every scoped row that applies to the agent on
// top of Common, broadest first, so the most specific scope wins per field.
func (m *BrowserAIManager) resolveControlsForAgent(ctx context.Context, common *BrowserControlSettings, rows []BrowserControlSettings, agentEmail, agentUsername, agentUPN string, org *AgentOrgContext) (*BrowserControlSettings, error) {
	eff := *common
	applicable := make([]BrowserControlSettings, 0, len(rows))
	for _, row := range rows {
		if ScopeAppliesToAgent(row.ScopeType, row.ScopeID, row.ScopeLabel, agentEmail, agentUsername, agentUPN, org) {
			applicable = append(applicable, row)
		}
	}
	sort.SliceStable(applicable, func(i, j int) bool {
		ri := AgentTargetScopeRank(applicable[i].ScopeType, applicable[i].ScopeID)
		rj := AgentTargetScopeRank(applicable[j].ScopeType, applicable[j].ScopeID)
		if ri != rj {
			return ri < rj
		}
		return applicable[i].ID < applicable[j].ID
	})
	applied := make([]string, 0, 8)
	for i := range applicable {
		row := applicable[i]
		fields := m.scopedOverrideFields(ctx, &row, common)
		if len(fields) == 0 {
			continue
		}
		pv := eff.PolicyVersion
		if err := applyControlOverrides(&eff, &row, fields); err != nil {
			return nil, err
		}
		// policy_version must never go backwards for an agent.
		if pv > eff.PolicyVersion {
			eff.PolicyVersion = pv
		}
		eff.ID = row.ID
		eff.ScopeType = row.ScopeType
		eff.ScopeID = row.ScopeID
		eff.ScopeLabel = row.ScopeLabel
		if row.UpdatedAt.After(eff.UpdatedAt) {
			eff.UpdatedAt = row.UpdatedAt
		}
		applied = append(applied, fields...)
	}
	eff.OverriddenFields = joinOverriddenFields(applied)
	fillControlDefaults(&eff)
	return &eff, nil
}
