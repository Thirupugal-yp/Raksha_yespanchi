package logstore

import (
	"context"
	"fmt"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/oracleconn"
)

// OracleConfig is logs_store Oracle config (same JSON shape as Postgres).
type OracleConfig = oracleconn.Config

func oracleLogConfigFromAny(raw any) (*OracleConfig, error) {
	var cfg *OracleConfig
	switch c := raw.(type) {
	case *OracleConfig:
		cfg = c
	case OracleConfig:
		cp := c
		cfg = &cp
	case *PostgresConfig:
		cfg = &OracleConfig{
			Host:         c.Host,
			Port:         c.Port,
			User:         c.User,
			Password:     c.Password,
			DBName:       c.DBName,
			SSLMode:      c.SSLMode,
			MaxIdleConns: c.MaxIdleConns,
			MaxOpenConns: c.MaxOpenConns,
			ConnMaxLifetime: c.ConnMaxLifetime,
		}
	case *MysqlConfig:
		cfg = &OracleConfig{
			Host:         c.Host,
			Port:         c.Port,
			User:         c.User,
			Password:     c.Password,
			DBName:       c.DBName,
			SSLMode:      c.SSLMode,
			MaxIdleConns: c.MaxIdleConns,
			MaxOpenConns: c.MaxOpenConns,
			ConnMaxLifetime: c.ConnMaxLifetime,
		}
	default:
		return nil, fmt.Errorf("invalid oracle logstore config: %T", raw)
	}
	oracleconn.ApplyServiceNameFromEnv(cfg)
	return cfg, nil
}

// newOracleLogStore opens Oracle for logs. Postgres-only features (matviews, GIN
// indexes, version gate) are skipped — core log CRUD/search still work.
func newOracleLogStore(ctx context.Context, config *OracleConfig, logger schemas.Logger) (LogStore, error) {
	oracleconn.ApplyServiceNameFromEnv(config)
	if err := oracleconn.Validate(config); err != nil {
		return nil, err
	}
	dsn := oracleconn.BuildDSN(config)
	logger.Debug("logstore: oracle target host=%s port=%s service=%s",
		config.Host.GetValue(), config.Port.GetValue(), oracleconn.ServiceName(config))

	logger.Info("logstore: opening oracle migration connection pool")
	mDb, err := oracleconn.Open(dsn, newGormLogger(logger))
	if err != nil {
		return nil, err
	}
	logger.Info("logstore: running schema migrations on oracle")
	if err := triggerMigrations(ctx, mDb, logger); err != nil {
		oracleconn.Close(mDb, logger)
		return nil, err
	}
	oracleconn.Close(mDb, logger)

	logger.Info("logstore: opening oracle runtime connection pool")
	db, err := oracleconn.Open(dsn, newGormLogger(logger))
	if err != nil {
		return nil, err
	}
	if err := oracleconn.ApplyPoolTuning(db, config); err != nil {
		oracleconn.Close(db, logger)
		return nil, err
	}

	logger.Info("logstore: oracle log store ready (matviews/GIN indexes are Postgres-only and skipped)")
	return &RDBLogStore{db: db, logger: logger}, nil
}
