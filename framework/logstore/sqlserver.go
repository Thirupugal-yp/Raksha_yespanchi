package logstore

import (
	"context"
	"fmt"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/sqlserverconn"
)

// SQLServerConfig is logs_store SQL Server config (same JSON shape as Postgres).
type SQLServerConfig = sqlserverconn.Config

func sqlserverLogConfigFromAny(raw any) (*SQLServerConfig, error) {
	switch c := raw.(type) {
	case *SQLServerConfig:
		return c, nil
	case SQLServerConfig:
		cp := c
		return &cp, nil
	case *PostgresConfig:
		return &SQLServerConfig{
			Host:         c.Host,
			Port:         c.Port,
			User:         c.User,
			Password:     c.Password,
			DBName:       c.DBName,
			SSLMode:      c.SSLMode,
			MaxIdleConns: c.MaxIdleConns,
			MaxOpenConns: c.MaxOpenConns,
			ConnMaxLifetime: c.ConnMaxLifetime,
		}, nil
	case *MysqlConfig:
		return &SQLServerConfig{
			Host:         c.Host,
			Port:         c.Port,
			User:         c.User,
			Password:     c.Password,
			DBName:       c.DBName,
			SSLMode:      c.SSLMode,
			MaxIdleConns: c.MaxIdleConns,
			MaxOpenConns: c.MaxOpenConns,
			ConnMaxLifetime: c.ConnMaxLifetime,
		}, nil
	default:
		return nil, fmt.Errorf("invalid sqlserver logstore config: %T", raw)
	}
}

// newSQLServerLogStore opens SQL Server for logs. Postgres-only features
// (matviews, GIN indexes, version gate) are skipped.
func newSQLServerLogStore(ctx context.Context, config *SQLServerConfig, logger schemas.Logger) (LogStore, error) {
	if err := sqlserverconn.Validate(config); err != nil {
		return nil, err
	}
	dsn := sqlserverconn.BuildDSN(config)
	logger.Debug("logstore: sqlserver target host=%s port=%s db=%s",
		config.Host.GetValue(), config.Port.GetValue(), config.DBName.GetValue())

	logger.Info("logstore: opening sqlserver migration connection pool")
	mDb, err := sqlserverconn.Open(dsn, newGormLogger(logger))
	if err != nil {
		return nil, err
	}
	logger.Info("logstore: running schema migrations on sqlserver")
	if err := triggerMigrations(ctx, mDb, logger); err != nil {
		sqlserverconn.Close(mDb, logger)
		return nil, err
	}
	sqlserverconn.Close(mDb, logger)

	logger.Info("logstore: opening sqlserver runtime connection pool")
	db, err := sqlserverconn.Open(dsn, newGormLogger(logger))
	if err != nil {
		return nil, err
	}
	if err := sqlserverconn.ApplyPoolTuning(db, config); err != nil {
		sqlserverconn.Close(db, logger)
		return nil, err
	}

	logger.Info("logstore: sqlserver log store ready (matviews/GIN indexes are Postgres-only and skipped)")
	return &RDBLogStore{db: db, logger: logger}, nil
}
