package configstore

import (
	"context"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore/tables"
	oracle "github.com/godoes/gorm-oracle"
	"gorm.io/driver/mysql"
	"gorm.io/driver/postgres"
	"gorm.io/driver/sqlite"
	"gorm.io/driver/sqlserver"
	"gorm.io/gorm"
	"gorm.io/gorm/schema"
)

type schemaTestLogger struct{}

func (schemaTestLogger) Debug(string, ...any)                   {}
func (schemaTestLogger) Info(string, ...any)                    {}
func (schemaTestLogger) Warn(string, ...any)                    {}
func (schemaTestLogger) Error(string, ...any)                   {}
func (schemaTestLogger) Fatal(string, ...any)                   {}
func (schemaTestLogger) SetLevel(schemas.LogLevel)              {}
func (schemaTestLogger) SetOutputType(schemas.LoggerOutputType) {}
func (schemaTestLogger) LogHTTPRequest(schemas.LogLevel, string) schemas.LogEventBuilder {
	return schemas.NoopLogEvent
}

func allConfigstoreModels() []any {
	models := []any{
		&tables.TableConfigHash{},
		&tables.TableBudget{},
		&tables.TableRateLimit{},
		&tables.TableProvider{},
		&tables.TableKey{},
		&tables.TableModel{},
		&tables.TableOauthConfig{},
		&tables.TableOauthToken{},
		&tables.TableOauthUserSession{},
		&tables.TableOauthUserToken{},
		&tables.TableMCPClient{},
		&tables.TableMCPPerUserHeaderCredential{},
		&tables.TableMCPPerUserHeaderFlow{},
		&tables.TableMCPLibrary{},
		&tables.TableOAuth2Client{},
		&tables.TableOAuth2AuthorizeRequest{},
		&tables.TableOAuth2RefreshToken{},
		&tables.TableClientConfig{},
		&tables.TableEnvKey{},
		&tables.TableVectorStoreConfig{},
		&tables.TableLogStoreConfig{},
		&tables.TableCustomer{},
		&tables.TableTeam{},
		&tables.TableTeamMember{},
		&tables.TableVirtualKey{},
		&tables.TableVirtualKeyProviderConfig{},
		&tables.TableVirtualKeyProviderConfigKey{},
		&tables.TableVirtualKeyMCPConfig{},
		&tables.TableGovernanceConfig{},
		&tables.TableModelPricing{},
		&tables.TablePricingOverride{},
		&tables.TablePlugin{},
		&tables.TableFrameworkConfig{},
		&tables.SessionsTable{},
		&tables.TempToken{},
		&tables.TableModelConfig{},
		&tables.TableRoutingRule{},
		&tables.TableRoutingTarget{},
		&tables.TableFolder{},
		&tables.TablePrompt{},
		&tables.TablePromptVersion{},
		&tables.TablePromptVersionMessage{},
		&tables.TablePromptSession{},
		&tables.TablePromptSessionMessage{},
		&tables.TableModelParameters{},
		&tables.TableSkill{},
		&tables.TableSkillVersion{},
		&tables.TableSkillFile{},
		&tables.TableSkillFileBlob{},
		&tables.TableFeatureFlag{},
		&tables.TableUser{},
		&tables.TableSMTPConfig{},
		&tables.TableLoginLockout{},
		&tables.TablePasswordResetOTP{},
		&tables.TableLoginDevice{},
	}
	return append(models, tables.WorkspaceModels()...)
}

func TestFreshMigrationsCreateAllConfigstoreTablesAndRecoverMissingWorkspace(t *testing.T) {
	ctx := context.Background()
	dbPath := filepath.Join(t.TempDir(), "config_fresh.db")
	store, err := NewConfigStore(ctx, &Config{
		Enabled: true,
		Type:    ConfigStoreTypeSQLite,
		Config:  &SQLiteConfig{Path: dbPath},
	}, schemaTestLogger{})
	if err != nil {
		t.Fatalf("NewConfigStore failed: %v", err)
	}
	defer func() {
		_ = store.Close(ctx)
	}()

	rdb := store.(*RDBConfigStore)
	mg := rdb.DB().Migrator()
	for _, model := range allConfigstoreModels() {
		if !mg.HasTable(model) {
			t.Fatalf("missing table for model %T after fresh migrations", model)
		}
	}
	if !mg.HasColumn(&tables.TableAlertChannel{}, "encryption_status") {
		t.Fatal("alert_channels.encryption_status missing after migrations")
	}

	// Simulate an upgraded DB that ran add_workspace_feature_tables before
	// TableVirtualKeyBusinessUnit was added, then re-run triggerMigrations.
	if err := mg.DropTable(&tables.TableVirtualKeyBusinessUnit{}); err != nil {
		t.Fatalf("drop table for upgrade simulation: %v", err)
	}
	if err := rdb.DB().Exec("DELETE FROM migrations WHERE id = ?", "ensure_workspace_and_governance_tables_v1").Error; err != nil {
		t.Fatalf("delete migration marker: %v", err)
	}
	if err := triggerMigrations(ctx, rdb.DB(), schemaTestLogger{}); err != nil {
		t.Fatalf("triggerMigrations upgrade failed: %v", err)
	}
	if !mg.HasTable(&tables.TableVirtualKeyBusinessUnit{}) {
		t.Fatal("governance_virtual_key_business_units not recreated by upgrade migration")
	}

	// Verify CRUD on schemas touched for multi-DB compatibility.
	sess := &tables.SessionsTable{
		Token:     "tok-multidb-check-1",
		ExpiresAt: time.Now().UTC().Add(time.Hour),
		Username:  "admin",
		Role:      "admin",
	}
	if err := rdb.CreateSession(ctx, sess); err != nil {
		t.Fatalf("CreateSession failed: %v", err)
	}
	if got, err := rdb.GetSession(ctx, "tok-multidb-check-1"); err != nil || got == nil {
		t.Fatalf("GetSession failed: got=%v err=%v", got, err)
	}
	if err := rdb.CreateTempToken(ctx, &tables.TempToken{
		ID:         "tt-1",
		Token:      "raw-temp-tok-1",
		Scope:      "mcp_auth",
		ResourceID: "flow-123",
		ExpiresAt:  time.Now().UTC().Add(time.Hour),
	}); err != nil {
		t.Fatalf("CreateTempToken failed: %v", err)
	}
	exp := time.Now().UTC().Add(24 * time.Hour)
	if err := rdb.CreateVirtualKey(ctx, &tables.TableVirtualKey{
		ID:        "vk-multidb-1",
		Name:      "vk-multidb-1",
		Value:     schemas.SecretVar{Val: "sk-vk-multidb-1"},
		ExpiresAt: &exp,
	}); err != nil {
		t.Fatalf("CreateVirtualKey failed: %v", err)
	}
	if err := rdb.UpsertFeatureFlag(ctx, "flag.test", true, time.Now().UnixMilli()); err != nil {
		t.Fatalf("UpsertFeatureFlag failed: %v", err)
	}
}

func TestConfigstoreModelsMultiDBColumnAndIndexPortability(t *testing.T) {
	db, err := gorm.Open(sqlite.Open(":memory:"), &gorm.Config{
		DisableForeignKeyConstraintWhenMigrating: true,
	})
	if err != nil {
		t.Fatalf("open sqlite memory db: %v", err)
	}

	dtPrec := 3
	dialectors := map[string]gorm.Dialector{
		"sqlite":    sqlite.Dialector{},
		"postgres":  postgres.New(postgres.Config{}),
		"mysql":     mysql.New(mysql.Config{DefaultDatetimePrecision: &dtPrec}),
		"oracle":    oracle.New(oracle.Config{VarcharSizeIsCharLength: true}),
		"sqlserver": sqlserver.New(sqlserver.Config{}),
	}

	for _, model := range allConfigstoreModels() {
		stmt := &gorm.Statement{DB: db}
		if err := stmt.Parse(model); err != nil {
			t.Fatalf("parse schema for %T: %v", model, err)
		}

		// Verify indexed columns and composite index sizes across all 5 dialects.
		for dialName, dial := range dialectors {
			for _, field := range stmt.Schema.Fields {
				if field.DBName == "" {
					continue
				}
				sqlType := strings.ToUpper(dial.DataTypeOf(field))
				if sqlType == "JSON" {
					t.Errorf("model %T.%s (%s): raw type:json is unsupported on Oracle 19c / SQL Server", model, field.Name, dialName)
				}
				if dialName == "sqlserver" && sqlType == "TIMESTAMP" {
					t.Errorf("model %T.%s (sqlserver): TIMESTAMP maps to ROWVERSION, omit type:timestamp", model, field.Name)
				}
				hasIndex := field.PrimaryKey || field.Unique || field.UniqueIndex != "" || field.TagSettings["INDEX"] != "" || field.TagSettings["UNIQUE"] != ""
				if hasIndex && dialName != "sqlite" && (sqlType == "CLOB" || sqlType == "TEXT" || sqlType == "LONGTEXT" || sqlType == "NVARCHAR(MAX)") {
					t.Errorf("model %T.%s (%s): indexed/PK column cannot have unbounded LOB type %s", model, field.Name, dialName, sqlType)
				}
			}
		}

		for _, idx := range stmt.Schema.ParseIndexes() {
			totalChars := 0
			for _, opt := range idx.Fields {
				f := opt.Field
				switch f.DataType {
				case schema.String:
					sz := f.Size
					if sz == 0 {
						sz = 256
					}
					totalChars += sz
				default:
					totalChars += 8
				}
			}
			// InnoDB utf8mb4 max 3072 bytes => <= 768 chars; SQL Server nonclustered 1700 bytes => <= 850 chars.
			if totalChars > 768 {
				t.Errorf("model %T index %s composite string width %d chars exceeds MySQL utf8mb4 768-char limit", model, idx.Name, totalChars)
			}
		}
	}
}
