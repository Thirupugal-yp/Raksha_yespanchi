package sqlserverconn

import (
	"fmt"
	"net/url"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"gorm.io/driver/sqlserver"
	"gorm.io/gorm"
	gormlogger "gorm.io/gorm/logger"
)

// Config is the SQL Server connection shape. JSON tags match Postgres
// config_store fields so the same env.DB_HOST / DB_USER / … values work.
type Config struct {
	Host         *schemas.SecretVar `json:"host"`
	Port         *schemas.SecretVar `json:"port"`
	User         *schemas.SecretVar `json:"user"`
	Password     *schemas.SecretVar `json:"password"`
	DBName       *schemas.SecretVar `json:"db_name"`
	SSLMode      *schemas.SecretVar `json:"ssl_mode"`
	MaxIdleConns int                `json:"max_idle_conns"`
	MaxOpenConns int                `json:"max_open_conns"`
	ConnMaxLifetime string             `json:"conn_max_lifetime,omitempty"`
}

// Validate checks required SQL Server connection fields.
func Validate(config *Config) error {
	if config == nil {
		return fmt.Errorf("config is required")
	}
	if config.Host == nil || strings.TrimSpace(config.Host.GetValue()) == "" {
		return fmt.Errorf("sqlserver host is required")
	}
	if config.Port == nil || strings.TrimSpace(config.Port.GetValue()) == "" {
		return fmt.Errorf("sqlserver port is required")
	}
	if config.User == nil || strings.TrimSpace(config.User.GetValue()) == "" {
		return fmt.Errorf("sqlserver user is required")
	}
	if config.DBName == nil || strings.TrimSpace(config.DBName.GetValue()) == "" {
		return fmt.Errorf("sqlserver db name is required")
	}
	if config.Password == nil {
		return fmt.Errorf("sqlserver password is required")
	}
	return nil
}

// BuildDSN builds a go-mssqldb URL:
// sqlserver://user:pass@host:port?database=db&encrypt=disable
func BuildDSN(config *Config) string {
	password := ""
	if config.Password != nil {
		password = config.Password.GetValue()
	}
	u := &url.URL{
		Scheme: "sqlserver",
		User:   url.UserPassword(config.User.GetValue(), password),
		Host:   fmt.Sprintf("%s:%s", config.Host.GetValue(), config.Port.GetValue()),
	}
	q := url.Values{}
	q.Set("database", config.DBName.GetValue())
	switch enc := mapSQLServerEncrypt(config.SSLMode); enc {
	case "skip-verify":
		q.Set("encrypt", "true")
		q.Set("TrustServerCertificate", "true")
	default:
		q.Set("encrypt", enc)
	}
	u.RawQuery = q.Encode()
	return u.String()
}

func mapSQLServerEncrypt(ssl *schemas.SecretVar) string {
	if ssl == nil {
		return "disable"
	}
	switch strings.ToLower(strings.TrimSpace(ssl.GetValue())) {
	case "", "disable", "false", "0":
		return "disable"
	case "require", "true", "1", "verify-full", "verify-ca":
		// go-mssqldb: encrypt=true with TrustServerCertificate=false (default).
		return "true"
	case "skip-verify", "prefer":
		// Encrypted connection without validating the server certificate.
		// BuildDSN appends TrustServerCertificate via encrypt=true&TrustServerCertificate=true
		// by returning this sentinel; callers of BuildDSN set both query params.
		return "skip-verify"
	default:
		return "true"
	}
}

// Open opens a *gorm.DB against Microsoft SQL Server / Azure SQL.
func Open(dsn string, logger gormlogger.Interface) (*gorm.DB, error) {
	return gorm.Open(sqlserver.Open(dsn), &gorm.Config{
		Logger:                                   logger,
		DisableForeignKeyConstraintWhenMigrating: true,
	})
}

// ApplyPoolTuning applies optional pool settings, falling back to env DB_MAX_*.
func ApplyPoolTuning(db *gorm.DB, config *Config) error {
	if db == nil || config == nil {
		return nil
	}
	sqlDB, err := db.DB()
	if err != nil {
		return err
	}
	maxIdle := config.MaxIdleConns
	maxOpen := config.MaxOpenConns
	lifetime := config.ConnMaxLifetime
	if maxIdle <= 0 {
		maxIdle = envInt("DB_MAX_IDLE_CONNS", 0)
	}
	if maxOpen <= 0 {
		maxOpen = envInt("DB_MAX_OPEN_CONNS", 0)
	}
	if strings.TrimSpace(lifetime) == "" {
		lifetime = strings.TrimSpace(os.Getenv("DB_CONN_MAX_LIFETIME"))
	}
	if maxIdle > 0 {
		sqlDB.SetMaxIdleConns(maxIdle)
	}
	if maxOpen > 0 {
		sqlDB.SetMaxOpenConns(maxOpen)
	}
	if strings.TrimSpace(lifetime) != "" {
		d, err := time.ParseDuration(lifetime)
		if err != nil {
			return fmt.Errorf("invalid conn_max_lifetime: %w", err)
		}
		sqlDB.SetConnMaxLifetime(d)
	}
	return nil
}

func envInt(key string, fallback int) int {
	raw := strings.TrimSpace(os.Getenv(key))
	if raw == "" {
		return fallback
	}
	n, err := strconv.Atoi(raw)
	if err != nil {
		return fallback
	}
	return n
}

// Close closes the underlying sql.DB.
func Close(db *gorm.DB, logger schemas.Logger) {
	if db == nil {
		return
	}
	sqlDB, err := db.DB()
	if err != nil {
		if logger != nil {
			logger.Warn("sqlserverconn: failed to get sql.DB for close: %v", err)
		}
		return
	}
	if err := sqlDB.Close(); err != nil && logger != nil {
		logger.Warn("sqlserverconn: close error: %v", err)
	}
}
