package oracleconn

import (
	"os"
	"testing"

	"github.com/gateway/gateway/core/schemas"
)

func TestApplyServiceNameFromEnv(t *testing.T) {
	t.Setenv("DB_SERVICE_NAME", "ORCLPDB1")
	cfg := &Config{
		Host:   &schemas.SecretVar{Val: "localhost"},
		Port:   &schemas.SecretVar{Val: "1521"},
		User:   &schemas.SecretVar{Val: "u"},
		DBName: &schemas.SecretVar{Val: "ORCL"},
	}
	ApplyServiceNameFromEnv(cfg)
	if got := ServiceName(cfg); got != "ORCLPDB1" {
		t.Fatalf("ServiceName=%q want ORCLPDB1", got)
	}
	// Explicit ServiceName wins over env.
	cfg.ServiceName = &schemas.SecretVar{Val: "EXPLICIT"}
	_ = os.Setenv("DB_SERVICE_NAME", "ORCLPDB1")
	ApplyServiceNameFromEnv(cfg)
	if got := ServiceName(cfg); got != "EXPLICIT" {
		t.Fatalf("explicit ServiceName overridden: %q", got)
	}
}

func TestServiceNameFallsBackToDBName(t *testing.T) {
	t.Setenv("DB_SERVICE_NAME", "")
	cfg := &Config{DBName: &schemas.SecretVar{Val: "ORCL"}}
	if got := ServiceName(cfg); got != "ORCL" {
		t.Fatalf("ServiceName=%q want ORCL", got)
	}
}
