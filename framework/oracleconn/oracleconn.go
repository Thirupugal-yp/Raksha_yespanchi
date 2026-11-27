package oracleconn

import (
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/gateway/gateway/core/schemas"
	oracle "github.com/godoes/gorm-oracle"
	"gorm.io/gorm"
	gormlogger "gorm.io/gorm/logger"
	"gorm.io/gorm/schema"
)

// Config is the Oracle connection shape. JSON tags match Postgres/MySQL
// config_store fields so the same env.DB_HOST / DB_USER / … values work.
// ServiceName maps to DB_SERVICE_NAME (PDB/service); when empty, DBName is used.
type Config struct {
	Host         *schemas.SecretVar `json:"host"`
	Port         *schemas.SecretVar `json:"port"`
	User         *schemas.SecretVar `json:"user"`
	Password     *schemas.SecretVar `json:"password"`
	DBName       *schemas.SecretVar `json:"db_name"`
	ServiceName  *schemas.SecretVar `json:"service_name,omitempty"`
	SSLMode      *schemas.SecretVar `json:"ssl_mode"`
	MaxIdleConns int                `json:"max_idle_conns"`
	MaxOpenConns int                `json:"max_open_conns"`
	ConnMaxLifetime string             `json:"conn_max_lifetime,omitempty"`
}

// Validate checks required Oracle connection fields.
func Validate(config *Config) error {
	if config == nil {
		return fmt.Errorf("config is required")
	}
	if config.Host == nil || strings.TrimSpace(config.Host.GetValue()) == "" {
		return fmt.Errorf("oracle host is required")
	}
	if config.Port == nil || strings.TrimSpace(config.Port.GetValue()) == "" {
		return fmt.Errorf("oracle port is required")
	}
	if config.User == nil || strings.TrimSpace(config.User.GetValue()) == "" {
		return fmt.Errorf("oracle user is required")
	}
	if serviceName(config) == "" {
		return fmt.Errorf("oracle service name is required (set DB_SERVICE_NAME or DB_NAME)")
	}
	if config.Password == nil {
		return fmt.Errorf("oracle password is required")
	}
	return nil
}

// ServiceName prefers Config.ServiceName, then DB_SERVICE_NAME env, then DB_NAME.
func ServiceName(config *Config) string {
	if config == nil {
		return strings.TrimSpace(os.Getenv("DB_SERVICE_NAME"))
	}
	if config.ServiceName != nil {
		if v := strings.TrimSpace(config.ServiceName.GetValue()); v != "" {
			return v
		}
	}
	if env := strings.TrimSpace(os.Getenv("DB_SERVICE_NAME")); env != "" {
		return env
	}
	if config.DBName != nil {
		return strings.TrimSpace(config.DBName.GetValue())
	}
	return ""
}

func serviceName(config *Config) string { return ServiceName(config) }

// ApplyServiceNameFromEnv sets Config.ServiceName from DB_SERVICE_NAME when the
// field is empty so Oracle opens use an explicit service even when the shared
// Postgres-shaped config.json only carries DB_NAME.
func ApplyServiceNameFromEnv(config *Config) {
	if config == nil {
		return
	}
	if config.ServiceName != nil && strings.TrimSpace(config.ServiceName.GetValue()) != "" {
		return
	}
	if env := strings.TrimSpace(os.Getenv("DB_SERVICE_NAME")); env != "" {
		config.ServiceName = &schemas.SecretVar{Val: env}
	}
}

// BuildDSN builds a go-ora URL: oracle://user:pass@host:port/service
func BuildDSN(config *Config) string {
	password := ""
	if config.Password != nil {
		password = config.Password.GetValue()
	}
	options := map[string]string{
		"CONNECTION TIMEOUT": "30",
	}
	if ssl := mapOracleSSL(config.SSLMode); ssl != "" {
		options["SSL"] = ssl
		if ssl == "true" {
			options["SSL VERIFY"] = "false"
		}
	}
	port := 1521
	if config.Port != nil {
		if p, err := strconv.Atoi(strings.TrimSpace(config.Port.GetValue())); err == nil && p > 0 {
			port = p
		}
	}
	return oracle.BuildUrl(
		config.Host.GetValue(),
		port,
		ServiceName(config),
		config.User.GetValue(),
		password,
		options,
	)
}

func mapOracleSSL(ssl *schemas.SecretVar) string {
	if ssl == nil {
		return "false"
	}
	switch strings.ToLower(strings.TrimSpace(ssl.GetValue())) {
	case "", "disable", "false", "0":
		return "false"
	case "tcps", "require", "verify-ca", "verify-full", "true", "1":
		return "true"
	default:
		return "false"
	}
}

// Open opens a *gorm.DB against Oracle 19c / 19.3+.
// Uses pure-Go go-ora (no Instant Client required).
func Open(dsn string, logger gormlogger.Interface) (*gorm.DB, error) {
	dialector := oracle.New(oracle.Config{
		DSN:                     dsn,
		IgnoreCase:              true,
		NamingCaseSensitive:     false,
		VarcharSizeIsCharLength: true,
	})
	return gorm.Open(dialector, &gorm.Config{
		Logger:                                   logger,
		SkipDefaultTransaction:                   true,
		DisableForeignKeyConstraintWhenMigrating: true,
		PrepareStmt:                              false,
		CreateBatchSize:                          50,
		NamingStrategy: schema.NamingStrategy{
			// Oracle 19c supports up to 128-byte identifiers.
			IdentifierMaxLength: 128,
		},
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
			logger.Warn("oracleconn: failed to get sql.DB for close: %v", err)
		}
		return
	}
	if err := sqlDB.Close(); err != nil && logger != nil {
		logger.Warn("oracleconn: close error: %v", err)
	}
}
