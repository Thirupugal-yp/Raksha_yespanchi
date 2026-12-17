package lib

import (
	"os"
	"testing"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/logstore"
)

func TestApplyEnvDBTypeOverrideUnrecognizedFailsHard(t *testing.T) {
	t.Setenv("DB_TYPE", "mongodb")
	err := applyEnvDBTypeOverride(&ConfigData{}, "", "")
	if err == nil {
		t.Fatal("expected error for unrecognized DB_TYPE")
	}
}

func TestApplyEnvDBTypeOverrideEmptyNoOp(t *testing.T) {
	t.Setenv("DB_TYPE", "")
	cfg := &ConfigData{
		ConfigStoreConfig: &configstore.Config{Enabled: true, Type: configstore.ConfigStoreTypePostgres},
		LogsStoreConfig:   &logstore.Config{Enabled: true, Type: logstore.LogStoreTypePostgres},
	}
	if err := applyEnvDBTypeOverride(cfg, "c.db", "l.db"); err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if cfg.ConfigStoreConfig.Type != configstore.ConfigStoreTypePostgres {
		t.Fatalf("type changed unexpectedly: %s", cfg.ConfigStoreConfig.Type)
	}
}

func TestApplyEnvDBTypeOverrideMySQLRequiresEnv(t *testing.T) {
	t.Setenv("DB_TYPE", "mysql")
	for _, k := range []string{"DB_HOST", "DB_PORT", "DB_NAME", "DB_USER"} {
		os.Unsetenv(k)
	}
	err := applyEnvDBTypeOverride(&ConfigData{
		ConfigStoreConfig: &configstore.Config{Enabled: true, Type: configstore.ConfigStoreTypePostgres},
	}, "", "")
	if err == nil {
		t.Fatal("expected missing-env error for mysql")
	}
}

func TestApplyEnvDBTypeOverrideMySQLSuccess(t *testing.T) {
	t.Setenv("DB_TYPE", "mysql")
	t.Setenv("DB_HOST", "127.0.0.1")
	t.Setenv("DB_PORT", "3306")
	t.Setenv("DB_NAME", "gateway")
	t.Setenv("DB_USER", "root")
	cfg := &ConfigData{
		ConfigStoreConfig: &configstore.Config{Enabled: true, Type: configstore.ConfigStoreTypePostgres},
		LogsStoreConfig:   &logstore.Config{Enabled: true, Type: logstore.LogStoreTypePostgres},
	}
	if err := applyEnvDBTypeOverride(cfg, "", ""); err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if cfg.ConfigStoreConfig.Type != configstore.ConfigStoreTypeMySQL {
		t.Fatalf("config_store type=%s want mysql", cfg.ConfigStoreConfig.Type)
	}
	if cfg.LogsStoreConfig.Type != logstore.LogStoreTypeMySQL {
		t.Fatalf("logs_store type=%s want mysql", cfg.LogsStoreConfig.Type)
	}
}

func TestApplyEnvDBTypeOverrideSQLiteInjectsPaths(t *testing.T) {
	t.Setenv("DB_TYPE", "sqlite")
	cfg := &ConfigData{
		ConfigStoreConfig: &configstore.Config{Enabled: true, Type: configstore.ConfigStoreTypePostgres, Config: &configstore.PostgresConfig{}},
		LogsStoreConfig:   &logstore.Config{Enabled: true, Type: logstore.LogStoreTypePostgres, Config: &logstore.PostgresConfig{}},
	}
	if err := applyEnvDBTypeOverride(cfg, "/tmp/config.db", "/tmp/logs.db"); err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	sc, ok := cfg.ConfigStoreConfig.Config.(*configstore.SQLiteConfig)
	if !ok || sc.Path != "/tmp/config.db" {
		t.Fatalf("expected sqlite config path /tmp/config.db, got %#v", cfg.ConfigStoreConfig.Config)
	}
	lc, ok := cfg.LogsStoreConfig.Config.(*logstore.SQLiteConfig)
	if !ok || lc.Path != "/tmp/logs.db" {
		t.Fatalf("expected sqlite logs path /tmp/logs.db, got %#v", cfg.LogsStoreConfig.Config)
	}
}

func TestApplyEnvDBTypeOverrideOracleRequiresServiceOrName(t *testing.T) {
	t.Setenv("DB_TYPE", "oracle")
	t.Setenv("DB_HOST", "127.0.0.1")
	t.Setenv("DB_PORT", "1521")
	t.Setenv("DB_USER", "system")
	os.Unsetenv("DB_NAME")
	os.Unsetenv("DB_SERVICE_NAME")
	err := applyEnvDBTypeOverride(&ConfigData{}, "", "")
	if err == nil {
		t.Fatal("expected oracle service/name error")
	}
}

func TestValidateEnvDBConnectionOracleOK(t *testing.T) {
	t.Setenv("DB_HOST", "127.0.0.1")
	t.Setenv("DB_PORT", "1521")
	t.Setenv("DB_USER", "system")
	t.Setenv("DB_SERVICE_NAME", "ORCLPDB1")
	if err := validateEnvDBConnection("oracle"); err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
}
