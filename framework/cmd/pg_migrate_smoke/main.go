// Live Postgres migration smoke: opens configstore + logstore against DB_* from .env
// and verifies migrations complete.
package main

import (
	"bufio"
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/gateway/gateway/framework/postgresconn"
)

type simpleLogger struct{}

func (simpleLogger) Debug(msg string, args ...any) { fmt.Printf("[DBG] "+msg+"\n", args...) }
func (simpleLogger) Info(msg string, args ...any)  { fmt.Printf("[INF] "+msg+"\n", args...) }
func (simpleLogger) Warn(msg string, args ...any)  { fmt.Printf("[WRN] "+msg+"\n", args...) }
func (simpleLogger) Error(msg string, args ...any) { fmt.Printf("[ERR] "+msg+"\n", args...) }
func (simpleLogger) Fatal(msg string, args ...any) {
	fmt.Printf("[FTL] "+msg+"\n", args...)
	os.Exit(1)
}
func (simpleLogger) SetLevel(schemas.LogLevel)                             {}
func (simpleLogger) SetOutputType(schemas.LoggerOutputType)                {}
func (simpleLogger) LogHTTPRequest(schemas.LogLevel, string) schemas.LogEventBuilder {
	return schemas.NoopLogEvent
}

func main() {
	loadDotEnv()
	host, port := getenv("DB_HOST"), getenv("DB_PORT")
	name, user, pass := getenv("DB_NAME"), getenv("DB_USER"), getenv("DB_PASSWORD")
	ssl := getenv("DB_SSL_MODE")
	if ssl == "" {
		ssl = "disable"
	}
	if host == "" || name == "" || user == "" {
		fmt.Println("FAIL: missing DB_*")
		os.Exit(1)
	}
	fmt.Printf("=== Postgres migration smoke ===\n%s@%s:%s/%s\n", user, host, port, name)

	logger := simpleLogger{}
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Minute)
	defer cancel()

	base := postgresconn.Config{
		Host:     schemas.NewSecretVar(host),
		Port:     schemas.NewSecretVar(port),
		User:     schemas.NewSecretVar(user),
		Password: schemas.NewSecretVar(pass),
		DBName:   schemas.NewSecretVar(name),
		SSLMode:  schemas.NewSecretVar(ssl),
	}
	csCfg := base
	lsCfg := &logstore.PostgresConfig{Config: base}

	fmt.Println("--- configstore NewConfigStore (runs migrations) ---")
	cs, err := configstore.NewConfigStore(ctx, &configstore.Config{
		Enabled: true,
		Type:    configstore.ConfigStoreTypePostgres,
		Config:  &csCfg,
	}, logger)
	if err != nil {
		fmt.Println("CONFIGSTORE FAIL:", err)
		os.Exit(1)
	}
	if cs != nil {
		_ = cs.Close(ctx)
	}
	fmt.Println("CONFIGSTORE PASS")

	fmt.Println("--- logstore NewLogStore (runs migrations) ---")
	ls, err := logstore.NewLogStore(ctx, &logstore.Config{
		Enabled: true,
		Type:    logstore.LogStoreTypePostgres,
		Config:  lsCfg,
	}, logger)
	if err != nil {
		fmt.Println("LOGSTORE FAIL:", err)
		os.Exit(1)
	}
	if ls != nil {
		_ = ls.Close(ctx)
	}
	fmt.Println("LOGSTORE PASS")
	fmt.Println("\nRESULT: POSTGRES FULL MIGRATION PASS")
}

func loadDotEnv() {
	for _, c := range []string{".env", "../.env", "../../.env"} {
		f, err := os.Open(c)
		if err != nil {
			continue
		}
		defer f.Close()
		sc := bufio.NewScanner(f)
		for sc.Scan() {
			line := strings.TrimSpace(sc.Text())
			if line == "" || strings.HasPrefix(line, "#") {
				continue
			}
			k, v, ok := strings.Cut(line, "=")
			if !ok {
				continue
			}
			k, v = strings.TrimSpace(k), strings.TrimSpace(v)
			if os.Getenv(k) == "" {
				_ = os.Setenv(k, v)
			}
		}
		fmt.Println("loaded", filepath.Clean(c))
		return
	}
}

func getenv(k string) string { return strings.TrimSpace(os.Getenv(k)) }
