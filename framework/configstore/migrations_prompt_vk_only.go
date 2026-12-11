package configstore

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"os"
	"strings"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/migrator"
	"gorm.io/gorm"
)

// Prompt Repository is Virtual-Key-only. This migration rewrites the saved config
// (model_params_json) of prompt versions and sessions:
//
//   - the removed "direct provider API key" fields are dropped; a row that relied on one and has
//     no Virtual Key is flagged "needs_vk": true so the UI can ask the owner to pick a key;
//   - Virtual Keys are stored as IDs, never as raw secrets (secrets are mapped to IDs, secrets
//     that no longer resolve are dropped).
//
// Safety: every changed row is copied to prompt_params_vk_only_backup first (a row whose backup
// fails is left untouched), work is batched, the rewrite is idempotent, and
// PROMPT_REPO_VK_ONLY_DRY_RUN=true only reports counts without writing or recording the migration.

const (
	promptVKOnlyMigrationID = "prompt_repo_vk_only_model_params"
	promptVKOnlyDryRunEnv   = "PROMPT_REPO_VK_ONLY_DRY_RUN"
	promptVKOnlyBatchSize   = 500
	promptVKOnlyBackupTable = "prompt_params_vk_only_backup"
	vkSecretPrefix          = "sk-uf-"
)

var (
	promptDirectKeyFields = []string{"api_key_id", "prompt_allowed_api_keys", "api_key", "apiKey", "direct_api_key"}
	promptVKRefLists      = []string{"prompt_allowed_virtual_keys", "prompt_extra_virtual_keys"}
)

type promptParamsVKOnlyBackup struct {
	ID          uint      `gorm:"primaryKey;autoIncrement"`
	SourceTable string    `gorm:"column:source_table;size:64;index"`
	RowID       string    `gorm:"column:row_id;size:128;index"`
	Original    string    `gorm:"type:text"`
	CreatedAt   time.Time `gorm:"autoCreateTime"`
}

func (promptParamsVKOnlyBackup) TableName() string { return promptVKOnlyBackupTable }

type promptVKOnlyStats struct {
	Scanned, Changed, NeedsVK, DirectKeysDropped, SecretsConverted, Skipped int
}

func jsonStringList(raw any) []string {
	switch t := raw.(type) {
	case []any:
		out := make([]string, 0, len(t))
		for _, v := range t {
			if s, ok := v.(string); ok {
				if s = strings.TrimSpace(s); s != "" {
					out = append(out, s)
				}
			}
		}
		return out
	case []string:
		return t
	case string:
		var out []string
		for _, s := range strings.Split(t, ",") {
			if s = strings.TrimSpace(s); s != "" {
				out = append(out, s)
			}
		}
		return out
	}
	return nil
}

func isVKSecretRef(s string) bool {
	return len(s) >= len(vkSecretPrefix) && strings.EqualFold(s[:len(vkSecretPrefix)], vkSecretPrefix)
}

// rewritePromptParamsForVKOnly is the pure transform behind the migration. secretToID maps a raw
// VK secret to its ID. It returns the new JSON, whether anything changed, and counters.
func rewritePromptParamsForVKOnly(raw string, secretToID map[string]string, st *promptVKOnlyStats) (string, bool) {
	dec := json.NewDecoder(strings.NewReader(raw))
	dec.UseNumber() // keep numeric precision (e.g. max_tokens) byte-for-byte
	var params map[string]any
	if err := dec.Decode(&params); err != nil || params == nil {
		return raw, false
	}
	changed := false

	droppedDirect := false
	for _, f := range promptDirectKeyFields {
		if _, ok := params[f]; ok {
			delete(params, f)
			droppedDirect = true
			changed = true
		}
	}
	if droppedDirect {
		st.DirectKeysDropped++
	}

	toID := func(ref string) (string, bool) {
		if !isVKSecretRef(ref) {
			return ref, true
		}
		if id, ok := secretToID[ref]; ok {
			st.SecretsConverted++
			return id, true
		}
		return "", false
	}

	for _, key := range promptVKRefLists {
		rawList, ok := params[key]
		if !ok {
			continue
		}
		list := jsonStringList(rawList)
		out := make([]any, 0, len(list))
		for _, ref := range list {
			id, keep := toID(ref)
			if !keep {
				continue
			}
			dup := false
			for _, existing := range out {
				if existing == id {
					dup = true
					break
				}
			}
			if !dup {
				out = append(out, id)
			}
		}
		// Only count a change when the content differs from what was stored.
		before, _ := json.Marshal(rawList)
		after, _ := json.Marshal(out)
		if !bytes.Equal(before, after) {
			params[key] = out
			changed = true
		}
	}

	selected, hasSelected := params["virtual_key_id"].(string)
	selected = strings.TrimSpace(selected)
	if hasSelected && isVKSecretRef(selected) {
		if id, ok := secretToID[selected]; ok {
			params["virtual_key_id"] = id
			st.SecretsConverted++
		} else {
			params["virtual_key_id"] = ""
		}
		changed = true
		selected, _ = params["virtual_key_id"].(string)
	}

	if droppedDirect {
		hasVK := selected != "" && selected != "__auto__" && selected != "__none__"
		if !hasVK {
			if list := jsonStringList(params["prompt_allowed_virtual_keys"]); len(list) > 0 {
				hasVK = true
			}
		}
		if !hasVK {
			if cur, _ := params["needs_vk"].(bool); !cur {
				params["needs_vk"] = true
				st.NeedsVK++
			}
		}
	}

	if !changed {
		return raw, false
	}
	out, err := json.Marshal(params)
	if err != nil {
		return raw, false
	}
	return string(out), true
}

func loadVKSecretMap(ctx context.Context, db *gorm.DB) (map[string]string, error) {
	var keys []tables.TableVirtualKey
	if err := db.WithContext(ctx).Select("id", "value").Find(&keys).Error; err != nil {
		return nil, err
	}
	out := make(map[string]string, len(keys))
	for i := range keys {
		if v := strings.TrimSpace(keys[i].Value.GetValue()); v != "" {
			out[v] = keys[i].ID
		}
	}
	return out, nil
}

func rowString(v any) string {
	switch t := v.(type) {
	case nil:
		return ""
	case string:
		return t
	case []byte:
		return string(t)
	default:
		return fmt.Sprint(t)
	}
}

// rewritePromptParamsTable processes one table in id-ordered batches.
func rewritePromptParamsTable(ctx context.Context, db *gorm.DB, table string, secretToID map[string]string, dryRun bool, logger schemas.Logger) (promptVKOnlyStats, error) {
	var st promptVKOnlyStats
	if !db.Migrator().HasTable(table) {
		return st, nil
	}
	lastID := ""
	for {
		var rows []map[string]any
		q := db.WithContext(ctx).Table(table).Select("id", "model_params_json").
			Where("model_params_json IS NOT NULL")
		if lastID != "" {
			// ids are compared as text so one code path works for string and numeric keys.
			q = q.Where("CAST(id AS CHAR(128)) > ?", lastID)
		}
		if err := q.Order("CAST(id AS CHAR(128)) ASC").Limit(promptVKOnlyBatchSize).Find(&rows).Error; err != nil {
			return st, fmt.Errorf("scan %s: %w", table, err)
		}
		if len(rows) == 0 {
			return st, nil
		}
		for _, row := range rows {
			id := rowString(row["id"])
			lastID = id
			original := rowString(row["model_params_json"])
			if strings.TrimSpace(original) == "" {
				continue
			}
			st.Scanned++
			updated, changed := rewritePromptParamsForVKOnly(original, secretToID, &st)
			if !changed {
				continue
			}
			st.Changed++
			if dryRun {
				continue
			}
			err := db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
				if err := tx.Create(&promptParamsVKOnlyBackup{SourceTable: table, RowID: id, Original: original}).Error; err != nil {
					return fmt.Errorf("backup: %w", err)
				}
				return tx.Table(table).Where("id = ?", row["id"]).Update("model_params_json", updated).Error
			})
			if err != nil {
				// Never lose data: a row we cannot back up stays exactly as it was.
				st.Skipped++
				st.Changed--
				logger.Warn("[configstore] %s: skipped %s row %s: %v", promptVKOnlyMigrationID, table, id, err)
			}
		}
		if len(rows) < promptVKOnlyBatchSize {
			return st, nil
		}
	}
}

func migrationPromptRepoVKOnlyModelParams(ctx context.Context, db *gorm.DB, logger schemas.Logger) error {
	logger.Info("[configstore] starting migration %s", promptVKOnlyMigrationID)
	defer logger.Info("[configstore] finished migration %s", promptVKOnlyMigrationID)

	dryRun := strings.EqualFold(strings.TrimSpace(os.Getenv(promptVKOnlyDryRunEnv)), "true")

	run := func(tx *gorm.DB, dry bool) error {
		if !dry {
			if err := tx.WithContext(ctx).AutoMigrate(&promptParamsVKOnlyBackup{}); err != nil {
				return fmt.Errorf("create backup table: %w", err)
			}
		}
		secretToID, err := loadVKSecretMap(ctx, tx)
		if err != nil {
			return fmt.Errorf("load virtual keys: %w", err)
		}
		for _, table := range []string{"prompt_versions", "prompt_sessions"} {
			st, err := rewritePromptParamsTable(ctx, tx, table, secretToID, dry, logger)
			if err != nil {
				return err
			}
			logger.Info("[configstore] %s %s: scanned=%d changed=%d direct_keys_dropped=%d secrets_converted=%d needs_vk=%d skipped=%d dry_run=%v",
				promptVKOnlyMigrationID, table, st.Scanned, st.Changed, st.DirectKeysDropped, st.SecretsConverted, st.NeedsVK, st.Skipped, dry)
		}
		return nil
	}

	if dryRun {
		// Report only. The migration is NOT recorded, so the real run happens on the next start.
		return run(db, true)
	}
	m := migrator.New(db, migrator.DefaultOptions, []*migrator.Migration{{
		ID:       promptVKOnlyMigrationID,
		Migrate:  func(tx *gorm.DB) error { return run(tx, false) },
		Rollback: func(tx *gorm.DB) error { return nil }, // restore from prompt_params_vk_only_backup if ever needed
	}})
	if err := m.Migrate(); err != nil {
		return fmt.Errorf("error while running %s migration: %w", promptVKOnlyMigrationID, err)
	}
	return nil
}
