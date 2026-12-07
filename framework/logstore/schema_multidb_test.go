package logstore

import (
	"context"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	oracle "github.com/godoes/gorm-oracle"
	"gorm.io/driver/mysql"
	"gorm.io/driver/postgres"
	"gorm.io/driver/sqlite"
	"gorm.io/driver/sqlserver"
	"gorm.io/gorm"
	"gorm.io/gorm/schema"
)

type logstoreTestLogger struct{}

func (logstoreTestLogger) Debug(string, ...any)                   {}
func (logstoreTestLogger) Info(string, ...any)                    {}
func (logstoreTestLogger) Warn(string, ...any)                    {}
func (logstoreTestLogger) Error(string, ...any)                   {}
func (logstoreTestLogger) Fatal(string, ...any)                   {}
func (logstoreTestLogger) SetLevel(schemas.LogLevel)              {}
func (logstoreTestLogger) SetOutputType(schemas.LoggerOutputType) {}
func (logstoreTestLogger) LogHTTPRequest(schemas.LogLevel, string) schemas.LogEventBuilder {
	return schemas.NoopLogEvent
}

func allLogstoreAndBrowserAIModels() []any {
	return []any{
		&Log{},
		&MCPToolLog{},
		&AsyncJob{},
		&BrowserAILog{},
		&BrowserAISearchLog{},
		&BrowserGuardRule{},
		&BrowserControlSettings{},
		&BrowserTargetWebsite{},
		&BrowserTargetApp{},
		&BrowserAIAgent{},
		&BrowserAIAgentSettings{},
		&BrowserAIAgentExtensionStatusEvent{},
		&BrowserGuardFleetConfig{},
		&BrowserAIWarningEmailLog{},
		&BrowserGuardRebuildLog{},
		&BrowserAILicenseRecord{},
		&BrowserAIInstallRecord{},
	}
}

func TestFreshLogstoreMigrationsAndBrowserAISchema(t *testing.T) {
	ctx := context.Background()
	dbPath := filepath.Join(t.TempDir(), "logs_fresh.db")
	store, err := NewLogStore(ctx, &Config{
		Enabled:       true,
		Type:          LogStoreTypeSQLite,
		RetentionDays: 30,
		Config:        &SQLiteConfig{Path: dbPath},
	}, logstoreTestLogger{})
	if err != nil {
		t.Fatalf("NewLogStore failed: %v", err)
	}
	defer func() {
		_ = store.Close(ctx)
	}()

	rdb := store.(*RDBLogStore)
	mg := rdb.db.Migrator()
	for _, coreModel := range []any{&Log{}, &MCPToolLog{}, &AsyncJob{}} {
		if !mg.HasTable(coreModel) {
			t.Fatalf("missing logstore table %T", coreModel)
		}
	}

	now := time.Now().UTC()
	meta := `{"env":"prod"}`
	cache := `{"hit":true,"hit_type":"direct"}`
	modelName := "gpt-4o-mini"
	userID := "u-1"
	if err := store.CreateIfNotExists(ctx, &Log{
		ID:         "log-multidb-1",
		Timestamp:  now,
		Object:     "chat.completion",
		Provider:   "openai",
		Model:      modelName,
		UserID:     &userID,
		Status:     "success",
		Metadata:   &meta,
		CacheDebug: cache,
		CreatedAt:  now,
	}); err != nil {
		t.Fatalf("CreateIfNotExists failed: %v", err)
	}

	if stats, err := store.GetStats(ctx, SearchFilters{}); err != nil || stats.TotalRequests != 1 {
		t.Fatalf("GetStats failed: stats=%+v err=%v", stats, err)
	}
	if metaKeys, err := store.GetDistinctMetadataKeys(ctx, 10, ""); err != nil || len(metaKeys["env"]) != 1 {
		t.Fatalf("GetDistinctMetadataKeys failed: keys=%v err=%v", metaKeys, err)
	}
	if models, err := store.GetDistinctModels(ctx, 10, ""); err != nil || len(models) != 1 {
		t.Fatalf("GetDistinctModels failed: models=%v err=%v", models, err)
	}
	if rankings, err := store.GetModelRankings(ctx, SearchFilters{}); err != nil || len(rankings.Rankings) != 1 {
		t.Fatalf("GetModelRankings failed: rankings=%+v err=%v", rankings, err)
	}
	if users, err := store.GetUserRankings(ctx, SearchFilters{}); err != nil || len(users.Rankings) != 1 {
		t.Fatalf("GetUserRankings failed: users=%+v err=%v", users, err)
	}

	// Browser AI schema migration + index + target domain CRUD check.
	mgr := NewBrowserAIManager(rdb.db)
	if !mgr.SchemaReady() {
		t.Fatal("expected BrowserAIManager.SchemaReady() true after init")
	}
	for _, m := range allLogstoreAndBrowserAIModels()[3:] {
		if !mg.HasTable(m) {
			t.Fatalf("missing browser_ai table for %T", m)
		}
	}
	for _, idx := range []struct {
		model any
		name  string
	}{
		{&BrowserTargetWebsite{}, "uq_browser_target_websites_domain_scope"},
		{&BrowserTargetWebsite{}, "idx_browser_target_websites_scope"},
		{&BrowserTargetApp{}, "uq_browser_target_apps_key_scope"},
		{&BrowserTargetApp{}, "idx_browser_target_apps_scope"},
		{&BrowserGuardRule{}, "idx_browser_guard_rules_scope"},
		{&BrowserControlSettings{}, "idx_browser_control_settings_scope"},
	} {
		if !mg.HasIndex(idx.model, idx.name) {
			t.Fatalf("missing index %s on %T", idx.name, idx.model)
		}
	}

	if err := mgr.CreateTarget(ctx, &BrowserTargetWebsite{
		Domain:    "claude.ai",
		Monitored: true,
		ScopeType: ScopeCommon,
	}); err != nil {
		t.Fatalf("CreateTarget common failed: %v", err)
	}
	if err := mgr.CreateTarget(ctx, &BrowserTargetWebsite{
		Domain:    "claude.ai",
		Monitored: false,
		ScopeType: ScopeCommon,
	}); err == nil {
		t.Fatal("expected duplicate common domain error")
	}
	if err := mgr.CreateTarget(ctx, &BrowserTargetWebsite{
		Domain:     "claude.ai",
		Monitored:  false,
		ScopeType:  ScopeUser,
		ScopeID:    "user-1",
		ScopeLabel: "User 1",
	}); err != nil {
		t.Fatalf("CreateTarget scoped override failed: %v", err)
	}

	apps, err := mgr.GetTargetApps(ctx, false)
	if err != nil {
		t.Fatalf("GetTargetApps failed: %v", err)
	}
	if len(apps) < 8 {
		t.Fatalf("expected seeded builtin target apps, got %d", len(apps))
	}
	if err := mgr.CreateTargetApp(ctx, &BrowserTargetApp{
		AppKey:     "custom-desk",
		Name:       "Custom Desk",
		Domain:     "custom.example.com",
		Platform:   "custom",
		ScopeType:  ScopeCommon,
		ScopeLabel: "Common",
	}); err != nil {
		t.Fatalf("CreateTargetApp common failed: %v", err)
	}
	if err := mgr.CreateTargetApp(ctx, &BrowserTargetApp{
		AppKey:    "custom-desk",
		Name:      "Custom Desk Dup",
		Domain:    "custom2.example.com",
		Platform:  "custom",
		ScopeType: ScopeCommon,
	}); err == nil {
		t.Fatal("expected duplicate common app_key error")
	}
	if err := mgr.CreateTargetApp(ctx, &BrowserTargetApp{
		AppKey:     "custom-desk",
		Name:       "Custom Desk User",
		Domain:     "custom.example.com",
		Platform:   "custom",
		ScopeType:  ScopeUser,
		ScopeID:    "user-1",
		ScopeLabel: "User 1",
	}); err != nil {
		t.Fatalf("CreateTargetApp scoped override failed: %v", err)
	}
}

func TestLogstoreDialectExpressionsAndMultiDBModels(t *testing.T) {
	for _, dial := range []string{"postgres", "sqlite", "mysql", "oracle", "sqlserver"} {
		w, s := cacheHitStatsQueryParts(dial)
		if w == "" || s == "" {
			t.Fatalf("%s cacheHitStatsQueryParts empty", dial)
		}
		if g := metadataObjectGuard(dial); g == "" {
			t.Fatalf("%s metadataObjectGuard empty", dial)
		}
	}
	wOra, sOra := cacheHitStatsQueryParts("oracle")
	if strings.Contains(strings.ToLower(wOra+sOra), "json_valid") || strings.Contains(strings.ToLower(wOra+sOra), "json_extract") {
		t.Fatalf("oracle cacheHitStatsQueryParts leaked SQLite functions: %s | %s", wOra, sOra)
	}

	db, err := gorm.Open(sqlite.Open(":memory:"), &gorm.Config{})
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

	for _, model := range allLogstoreAndBrowserAIModels() {
		stmt := &gorm.Statement{DB: db}
		if err := stmt.Parse(model); err != nil {
			t.Fatalf("parse schema for %T: %v", model, err)
		}
		for dialName, dial := range dialectors {
			for _, field := range stmt.Schema.Fields {
				if field.DBName == "" {
					continue
				}
				sqlType := strings.ToUpper(dial.DataTypeOf(field))
				if sqlType == "JSON" {
					t.Errorf("model %T.%s (%s): invalid type:json", model, field.Name, dialName)
				}
				hasIndex := field.PrimaryKey || field.Unique || field.UniqueIndex != "" || field.TagSettings["INDEX"] != "" || field.TagSettings["UNIQUE"] != ""
				if hasIndex && dialName != "sqlite" && (sqlType == "CLOB" || sqlType == "TEXT" || sqlType == "LONGTEXT" || sqlType == "NVARCHAR(MAX)") {
					t.Errorf("model %T.%s (%s): indexed/PK column cannot have LOB type %s", model, field.Name, dialName, sqlType)
				}
			}
		}
		for _, idx := range stmt.Schema.ParseIndexes() {
			totalChars := 0
			for _, opt := range idx.Fields {
				if opt.Field.DataType == schema.String {
					sz := opt.Field.Size
					if sz == 0 {
						sz = 256
					}
					totalChars += sz
				} else {
					totalChars += 8
				}
			}
			if totalChars > 768 {
				t.Errorf("model %T index %s width %d exceeds MySQL 768-char limit", model, idx.Name, totalChars)
			}
		}
	}
}
