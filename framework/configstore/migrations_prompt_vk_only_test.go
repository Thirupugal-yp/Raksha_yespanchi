package configstore

import (
	"context"
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore/tables"
	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

func TestRewritePromptParamsForVKOnly(t *testing.T) {
	secrets := map[string]string{"sk-uf-aaa111": "vk-1"}
	cases := []struct {
		name        string
		in          string
		wantChanged bool
		check       func(t *testing.T, out map[string]any)
	}{
		{"direct key only gets needs_vk", `{"api_key_id":"key-1","prompt_allowed_api_keys":["key-1"],"temperature":0.2,"max_tokens":9007199254740993}`, true,
			func(t *testing.T, o map[string]any) {
				if _, ok := o["api_key_id"]; ok {
					t.Fatal("api_key_id must be dropped")
				}
				if _, ok := o["prompt_allowed_api_keys"]; ok {
					t.Fatal("prompt_allowed_api_keys must be dropped")
				}
				if o["needs_vk"] != true {
					t.Fatalf("needs_vk expected, got %v", o["needs_vk"])
				}
			}},
		{"direct key plus VK keeps VK and no needs_vk", `{"api_key_id":"key-1","virtual_key_id":"vk-9"}`, true,
			func(t *testing.T, o map[string]any) {
				if o["virtual_key_id"] != "vk-9" || o["needs_vk"] != nil {
					t.Fatalf("unexpected: %v", o)
				}
			}},
		{"secret converted to id, unknown secret dropped", `{"virtual_key_id":"sk-uf-aaa111","prompt_allowed_virtual_keys":["sk-uf-aaa111","sk-uf-gone","vk-2","vk-2"],"prompt_extra_virtual_keys":["sk-uf-gone"]}`, true,
			func(t *testing.T, o map[string]any) {
				if o["virtual_key_id"] != "vk-1" {
					t.Fatalf("virtual_key_id: %v", o["virtual_key_id"])
				}
				list, _ := json.Marshal(o["prompt_allowed_virtual_keys"])
				if string(list) != `["vk-1","vk-2"]` {
					t.Fatalf("allowed list: %s", list)
				}
				if extra, _ := json.Marshal(o["prompt_extra_virtual_keys"]); string(extra) != `[]` {
					t.Fatalf("extra list: %s", extra)
				}
			}},
		{"already clean row is untouched", `{"virtual_key_id":"vk-1","prompt_allowed_virtual_keys":["vk-1"],"temperature":1}`, false, nil},
		{"wildcard preserved", `{"prompt_allowed_virtual_keys":["*"]}`, false, nil},
		{"invalid json untouched", `not json`, false, nil},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			var st promptVKOnlyStats
			out, changed := rewritePromptParamsForVKOnly(c.in, secrets, &st)
			if changed != c.wantChanged {
				t.Fatalf("changed=%v want %v (out=%s)", changed, c.wantChanged, out)
			}
			if !changed {
				if out != c.in {
					t.Fatalf("unchanged row must be returned byte-for-byte")
				}
				return
			}
			if strings.Contains(out, "sk-uf-") {
				t.Fatalf("secret must not survive: %s", out)
			}
			var parsed map[string]any
			if err := json.Unmarshal([]byte(out), &parsed); err != nil {
				t.Fatalf("output is not JSON: %v", err)
			}
			c.check(t, parsed)
			// idempotent: a second pass changes nothing
			again, changedAgain := rewritePromptParamsForVKOnly(out, secrets, &promptVKOnlyStats{})
			if changedAgain || again != out {
				t.Fatalf("migration must be idempotent: %s -> %s", out, again)
			}
		})
	}
	// numbers keep full precision
	var st promptVKOnlyStats
	out, _ := rewritePromptParamsForVKOnly(`{"api_key_id":"k","max_tokens":9007199254740993}`, secrets, &st)
	if !strings.Contains(out, "9007199254740993") {
		t.Fatalf("number precision lost: %s", out)
	}
}

func TestMigrationPromptRepoVKOnly_DBBackupBatchingAndDryRun(t *testing.T) {
	db, err := gorm.Open(sqlite.Open(":memory:"), &gorm.Config{})
	if err != nil {
		t.Fatal(err)
	}
	if err := db.AutoMigrate(allConfigstoreModels()...); err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	active := true
	if err := db.Create(&tables.TableVirtualKey{ID: "vk-1", Name: "vk", Value: *schemas.NewSecretVar("sk-uf-aaa111"), IsActive: &active}).Error; err != nil {
		t.Fatal(err)
	}
	if err := db.Create(&tables.TablePrompt{ID: "p1", Name: "P", CreatedAt: time.Now(), UpdatedAt: time.Now()}).Error; err != nil {
		t.Fatal(err)
	}
	legacy := `{"api_key_id":"key-1","prompt_allowed_api_keys":["key-1"],"virtual_key_id":"sk-uf-aaa111"}`
	clean := `{"virtual_key_id":"vk-1"}`
	// More rows than one batch so paging is exercised.
	total := promptVKOnlyBatchSize + 25
	for i := 0; i < total; i++ {
		params := legacy
		if i%5 == 0 {
			params = clean
		}
		v := &tables.TablePromptVersion{PromptID: "p1", VersionNumber: i + 1, Provider: "openai", Model: "gpt-4o", CreatedAt: time.Now()}
		if err := db.Create(v).Error; err != nil {
			t.Fatal(err)
		}
		if err := db.Model(&tables.TablePromptVersion{}).Where("id = ?", v.ID).Update("model_params_json", params).Error; err != nil {
			t.Fatal(err)
		}
	}

	// Dry run: nothing written, migration not recorded, no backup table.
	t.Setenv(promptVKOnlyDryRunEnv, "true")
	if err := migrationPromptRepoVKOnlyModelParams(ctx, db, schemaTestLogger{}); err != nil {
		t.Fatalf("dry run: %v", err)
	}
	var stillLegacy int64
	db.Model(&tables.TablePromptVersion{}).Where("model_params_json LIKE ?", "%api_key_id%").Count(&stillLegacy)
	if stillLegacy == 0 {
		t.Fatalf("dry run must not modify rows")
	}
	if db.Migrator().HasTable(promptVKOnlyBackupTable) {
		t.Fatalf("dry run must not create the backup table")
	}

	// Real run.
	t.Setenv(promptVKOnlyDryRunEnv, "")
	if err := migrationPromptRepoVKOnlyModelParams(ctx, db, schemaTestLogger{}); err != nil {
		t.Fatalf("migration: %v", err)
	}
	db.Model(&tables.TablePromptVersion{}).Where("model_params_json LIKE ?", "%api_key_id%").Count(&stillLegacy)
	if stillLegacy != 0 {
		t.Fatalf("%d rows still hold direct api key fields", stillLegacy)
	}
	var withSecret int64
	db.Model(&tables.TablePromptVersion{}).Where("model_params_json LIKE ?", "%sk-uf-%").Count(&withSecret)
	if withSecret != 0 {
		t.Fatalf("%d rows still hold a VK secret", withSecret)
	}
	var backups int64
	db.Table(promptVKOnlyBackupTable).Count(&backups)
	wantBackups := int64(0)
	for i := 0; i < total; i++ {
		if i%5 != 0 {
			wantBackups++
		}
	}
	if backups != wantBackups {
		t.Fatalf("backup rows = %d, want %d (only changed rows)", backups, wantBackups)
	}
	var sample tables.TablePromptVersion
	if err := db.Where("model_params_json LIKE ?", "%vk-1%").First(&sample).Error; err != nil {
		t.Fatal(err)
	}
	if sample.ModelParams["virtual_key_id"] != "vk-1" {
		t.Fatalf("virtual_key_id not converted to id: %v", sample.ModelParams)
	}

	// Re-run is a no-op (migration recorded + idempotent rewrite).
	if err := migrationPromptRepoVKOnlyModelParams(ctx, db, schemaTestLogger{}); err != nil {
		t.Fatalf("re-run: %v", err)
	}
	var backupsAfter int64
	db.Table(promptVKOnlyBackupTable).Count(&backupsAfter)
	if backupsAfter != backups {
		t.Fatalf("re-run must not add backups")
	}
}
