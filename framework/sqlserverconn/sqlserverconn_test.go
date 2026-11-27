package sqlserverconn

import (
	"strings"
	"testing"

	"github.com/gateway/gateway/core/schemas"
)

func TestBuildDSNSkipVerifyEncryptsWithoutTrustFailure(t *testing.T) {
	cfg := &Config{
		Host:     &schemas.SecretVar{Val: "localhost"},
		Port:     &schemas.SecretVar{Val: "1433"},
		User:     &schemas.SecretVar{Val: "sa"},
		Password: &schemas.SecretVar{Val: "x"},
		DBName:   &schemas.SecretVar{Val: "gateway"},
		SSLMode:  &schemas.SecretVar{Val: "skip-verify"},
	}
	dsn := BuildDSN(cfg)
	if !strings.Contains(dsn, "encrypt=true") {
		t.Fatalf("expected encrypt=true in DSN, got %s", dsn)
	}
	if !strings.Contains(strings.ToLower(dsn), "trustservercertificate=true") {
		t.Fatalf("expected TrustServerCertificate=true in DSN, got %s", dsn)
	}
}

func TestBuildDSNDisable(t *testing.T) {
	cfg := &Config{
		Host:     &schemas.SecretVar{Val: "localhost"},
		Port:     &schemas.SecretVar{Val: "1433"},
		User:     &schemas.SecretVar{Val: "sa"},
		Password: &schemas.SecretVar{Val: "x"},
		DBName:   &schemas.SecretVar{Val: "gateway"},
		SSLMode:  &schemas.SecretVar{Val: "disable"},
	}
	dsn := BuildDSN(cfg)
	if !strings.Contains(dsn, "encrypt=disable") {
		t.Fatalf("expected encrypt=disable, got %s", dsn)
	}
	if strings.Contains(strings.ToLower(dsn), "trustservercertificate") {
		t.Fatalf("disable should not set TrustServerCertificate: %s", dsn)
	}
}
