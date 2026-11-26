package configstore

import (
	"context"
	"fmt"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/sqlserverconn"
	"gorm.io/gorm"
)

// SQLServerConfig is the config_store SQL Server connection config.
type SQLServerConfig = sqlserverconn.Config

func sqlserverConfigFromAny(raw any) (*SQLServerConfig, error) {
	switch c := raw.(type) {
	case *SQLServerConfig:
		return c, nil
	case SQLServerConfig:
		cp := c
		return &cp, nil
	case *PostgresConfig:
		return sqlserverConfigFromPostgres(c), nil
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
		return nil, fmt.Errorf("invalid sqlserver config: %T", raw)
	}
}

func sqlserverConfigFromPostgres(pg *PostgresConfig) *SQLServerConfig {
	if pg == nil {
		return nil
	}
	return &SQLServerConfig{
		Host:         pg.Host,
		Port:         pg.Port,
		User:         pg.User,
		Password:     pg.Password,
		DBName:       pg.DBName,
		SSLMode:      pg.SSLMode,
		MaxIdleConns: pg.MaxIdleConns,
		MaxOpenConns: pg.MaxOpenConns,
		ConnMaxLifetime: pg.ConnMaxLifetime,
	}
}

func newSQLServerConfigStore(ctx context.Context, config *SQLServerConfig, logger schemas.Logger) (ConfigStore, error) {
	if err := sqlserverconn.Validate(config); err != nil {
		return nil, err
	}
	dsn := sqlserverconn.BuildDSN(config)
	logger.Debug("configstore: sqlserver target host=%s port=%s db=%s",
		config.Host.GetValue(), config.Port.GetValue(), config.DBName.GetValue())

	logger.Info("configstore: opening sqlserver migration connection pool")
	mDb, err := sqlserverconn.Open(dsn, newGormLogger(logger))
	if err != nil {
		logger.Error("configstore: failed to open sqlserver migration pool: %v", err)
		return nil, err
	}
	logger.Info("configstore: running schema migrations on sqlserver")
	if err := triggerMigrations(ctx, mDb, logger); err != nil {
		logger.Error("configstore: sqlserver schema migrations failed: %v", err)
		sqlserverconn.Close(mDb, logger)
		return nil, err
	}
	sqlserverconn.Close(mDb, logger)

	logger.Info("configstore: opening sqlserver runtime connection pool")
	db, err := sqlserverconn.Open(dsn, newGormLogger(logger))
	if err != nil {
		return nil, err
	}
	if err := sqlserverconn.ApplyPoolTuning(db, config); err != nil {
		sqlserverconn.Close(db, logger)
		return nil, err
	}
	RegisterVaultCallbacks(db)

	d := &RDBConfigStore{logger: logger}
	d.db.Store(db)

	d.migrateOnFreshFn = func(ctx context.Context, fn func(context.Context, *gorm.DB) error) error {
		tempDB, err := sqlserverconn.Open(dsn, newGormLogger(logger))
		if err != nil {
			return err
		}
		defer sqlserverconn.Close(tempDB, logger)
		return fn(ctx, tempDB)
	}

	d.refreshPoolFn = func(ctx context.Context) error {
		newDB, err := sqlserverconn.Open(dsn, newGormLogger(logger))
		if err != nil {
			return fmt.Errorf("failed to open fresh sqlserver runtime pool: %w", err)
		}
		if err := sqlserverconn.ApplyPoolTuning(newDB, config); err != nil {
			sqlserverconn.Close(newDB, logger)
			return err
		}
		RegisterVaultCallbacks(newDB)
		oldDB := d.db.Swap(newDB)
		if oldDB != nil {
			sqlserverconn.Close(oldDB, logger)
		}
		return nil
	}

	logger.Info("configstore: encrypting plaintext rows if encryption is enabled")
	if err := d.EncryptPlaintextRows(ctx); err != nil {
		sqlserverconn.Close(db, logger)
		return nil, fmt.Errorf("failed to encrypt plaintext rows: %w", err)
	}
	logger.Info("configstore: sqlserver config store ready")
	return d, nil
}
