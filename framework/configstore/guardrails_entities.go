package configstore

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"github.com/gateway/gateway/framework/configstore/tables"
	"gorm.io/gorm"
)

// GuardrailsBlob is the JSON shape stored in workspace_settings.guardrails_config.
type GuardrailsBlob struct {
	GuardrailRules     []GuardrailRuleBlob     `json:"guardrail_rules,omitempty"`
	GuardrailProviders []GuardrailProviderBlob `json:"guardrail_providers,omitempty"`
}

type GuardrailRuleBlob struct {
	ID                int      `json:"id"`
	Name              string   `json:"name"`
	Description       string   `json:"description,omitempty"`
	Enabled           bool     `json:"enabled"`
	CELExpression     string   `json:"cel_expression"`
	ApplyTo           string   `json:"apply_to"`
	SamplingRate      int      `json:"sampling_rate,omitempty"`
	Timeout           int      `json:"timeout,omitempty"`
	ProviderConfigIDs []int    `json:"provider_config_ids,omitempty"`
	VirtualKeyIDs     []string `json:"virtual_key_ids,omitempty"`
}

type GuardrailProviderBlob struct {
	ID           int            `json:"id"`
	ProviderName string         `json:"provider_name"`
	PolicyName   string         `json:"policy_name"`
	Enabled      bool           `json:"enabled"`
	Timeout      int            `json:"timeout,omitempty"`
	Config       map[string]any `json:"config,omitempty"`
}

func (s *RDBConfigStore) ListGuardrailRules(ctx context.Context) ([]tables.TableGuardrailRule, error) {
	var rows []tables.TableGuardrailRule
	err := s.DB().WithContext(ctx).Order("id asc").Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) ListGuardrailProviders(ctx context.Context) ([]tables.TableGuardrailProvider, error) {
	var rows []tables.TableGuardrailProvider
	err := s.DB().WithContext(ctx).Order("id asc").Find(&rows).Error
	return rows, err
}

func (s *RDBConfigStore) ReplaceGuardrailEntities(ctx context.Context, blob GuardrailsBlob) error {
	db := s.DB().WithContext(ctx)
	return db.Transaction(func(tx *gorm.DB) error {
		if err := tx.Session(&gorm.Session{AllowGlobalUpdate: true}).Delete(&tables.TableGuardrailRule{}).Error; err != nil {
			return err
		}
		if err := tx.Session(&gorm.Session{AllowGlobalUpdate: true}).Delete(&tables.TableGuardrailProvider{}).Error; err != nil {
			return err
		}
		now := time.Now().UTC()
		for _, p := range blob.GuardrailProviders {
			row := tables.TableGuardrailProvider{
				ID:           p.ID,
				ProviderName: p.ProviderName,
				PolicyName:   p.PolicyName,
				Enabled:      p.Enabled,
				Timeout:      p.Timeout,
				ParsedConfig: p.Config,
				CreatedAt:    now,
				UpdatedAt:    now,
			}
			if err := tx.Create(&row).Error; err != nil {
				return fmt.Errorf("create guardrail provider: %w", err)
			}
		}
		for _, r := range blob.GuardrailRules {
			row := tables.TableGuardrailRule{
				ID:                      r.ID,
				Name:                    r.Name,
				Description:             r.Description,
				Enabled:                 r.Enabled,
				CELExpression:           r.CELExpression,
				ApplyTo:                 r.ApplyTo,
				SamplingRate:            r.SamplingRate,
				Timeout:                 r.Timeout,
				ParsedProviderConfigIDs: append([]int(nil), r.ProviderConfigIDs...),
				ParsedVirtualKeyIDs:     append([]string(nil), r.VirtualKeyIDs...),
				CreatedAt:               now,
				UpdatedAt:               now,
			}
			if err := tx.Create(&row).Error; err != nil {
				return fmt.Errorf("create guardrail rule: %w", err)
			}
		}
		return nil
	})
}

func (s *RDBConfigStore) LoadGuardrailsBlobFromEntities(ctx context.Context) (GuardrailsBlob, bool, error) {
	rules, err := s.ListGuardrailRules(ctx)
	if err != nil {
		return GuardrailsBlob{}, false, err
	}
	providers, err := s.ListGuardrailProviders(ctx)
	if err != nil {
		return GuardrailsBlob{}, false, err
	}
	if len(rules) == 0 && len(providers) == 0 {
		return GuardrailsBlob{}, false, nil
	}
	blob := GuardrailsBlob{
		GuardrailRules:     make([]GuardrailRuleBlob, 0, len(rules)),
		GuardrailProviders: make([]GuardrailProviderBlob, 0, len(providers)),
	}
	for _, r := range rules {
		blob.GuardrailRules = append(blob.GuardrailRules, GuardrailRuleBlob{
			ID:                r.ID,
			Name:              r.Name,
			Description:       r.Description,
			Enabled:           r.Enabled,
			CELExpression:     r.CELExpression,
			ApplyTo:           r.ApplyTo,
			SamplingRate:      r.SamplingRate,
			Timeout:           r.Timeout,
			ProviderConfigIDs: append([]int(nil), r.ParsedProviderConfigIDs...),
			VirtualKeyIDs:     append([]string(nil), r.ParsedVirtualKeyIDs...),
		})
	}
	for _, p := range providers {
		blob.GuardrailProviders = append(blob.GuardrailProviders, GuardrailProviderBlob{
			ID:           p.ID,
			ProviderName: p.ProviderName,
			PolicyName:   p.PolicyName,
			Enabled:      p.Enabled,
			Timeout:      p.Timeout,
			Config:       p.ParsedConfig,
		})
	}
	return blob, true, nil
}

// EnsureGuardrailEntitiesMigrated seeds normalized tables from the JSON blob once.
func (s *RDBConfigStore) EnsureGuardrailEntitiesMigrated(ctx context.Context) error {
	if !s.DB().WithContext(ctx).Migrator().HasTable(&tables.TableGuardrailRule{}) {
		if err := s.DB().WithContext(ctx).AutoMigrate(&tables.TableGuardrailRule{}, &tables.TableGuardrailProvider{}); err != nil {
			return err
		}
	}
	var ruleCount, providerCount int64
	_ = s.DB().WithContext(ctx).Model(&tables.TableGuardrailRule{}).Count(&ruleCount).Error
	_ = s.DB().WithContext(ctx).Model(&tables.TableGuardrailProvider{}).Count(&providerCount).Error
	if ruleCount > 0 || providerCount > 0 {
		return nil
	}
	row, err := s.GetWorkspaceSetting(ctx, WorkspaceSettingGuardrailsConfig)
	if err != nil || row == nil || strings.TrimSpace(row.Data) == "" {
		return nil
	}
	var blob GuardrailsBlob
	if err := json.Unmarshal([]byte(row.Data), &blob); err != nil {
		return nil
	}
	if len(blob.GuardrailRules) == 0 && len(blob.GuardrailProviders) == 0 {
		return nil
	}
	return s.ReplaceGuardrailEntities(ctx, blob)
}

// SyncGuardrailsBlob persists both normalized rows and the workspace_settings JSON mirror.
func (s *RDBConfigStore) SyncGuardrailsBlob(ctx context.Context, blob GuardrailsBlob) error {
	if err := s.EnsureGuardrailEntitiesMigrated(ctx); err != nil {
		// Non-fatal if migrate already ran; continue to replace.
		_ = err
	}
	if err := s.ReplaceGuardrailEntities(ctx, blob); err != nil {
		return err
	}
	data, err := json.Marshal(blob)
	if err != nil {
		return err
	}
	return s.UpsertWorkspaceSetting(ctx, WorkspaceSettingGuardrailsConfig, string(data))
}
