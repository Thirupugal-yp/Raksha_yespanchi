package configstore

import (
	"context"
	"fmt"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/oracleconn"
	"gorm.io/gorm"
)

// OracleConfig is the config_store Oracle connection config.
type OracleConfig = oracleconn.Config

// oracleConfigFromAny accepts the shared env-shaped config used by Postgres
// (config.json + env.DB_*) or an explicit OracleConfig.
func oracleConfigFromAny(raw any) (*OracleConfig, error) {
	switch c := raw.(type) {
	case *OracleConfig:
		return c, nil
	case OracleConfig:
		cp := c
		return &cp, nil
	case *PostgresConfig:
		return oracleConfigFromPostgres(c), nil
	case *MysqlConfig:
		return &OracleConfig{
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
		return nil, fmt.Errorf("invalid oracle config: %T", raw)
	}
}

func oracleConfigFromPostgres(pg *PostgresConfig) *OracleConfig {
	if pg == nil {
		return nil
	}
	return &OracleConfig{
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

func newOracleConfigStore(ctx context.Context, config *OracleConfig, logger schemas.Logger) (ConfigStore, error) {
	if err := oracleconn.Validate(config); err != nil {
		return nil, err
	}
	dsn := oracleconn.BuildDSN(config)
	logger.Debug("configstore: oracle target host=%s port=%s service=%s",
		config.Host.GetValue(), config.Port.GetValue(), config.DBName.GetValue())

	logger.Info("configstore: opening oracle migration connection pool")
	mDb, err := oracleconn.Open(dsn, newGormLogger(logger))
	if err != nil {
		logger.Error("configstore: failed to open oracle migration pool: %v", err)
		return nil, err
	}
	logger.Info("configstore: running schema migrations on oracle")
	if err := triggerMigrations(ctx, mDb, logger); err != nil {
		logger.Error("configstore: oracle schema migrations failed: %v", err)
		oracleconn.Close(mDb, logger)
		return nil, err
	}
	oracleconn.Close(mDb, logger)

	logger.Info("configstore: opening oracle runtime connection pool")
	db, err := oracleconn.Open(dsn, newGormLogger(logger))
	if err != nil {
		return nil, err
	}
	if err := oracleconn.ApplyPoolTuning(db, config); err != nil {
		oracleconn.Close(db, logger)
		return nil, err
	}
	RegisterVaultCallbacks(db)

	d := &RDBConfigStore{logger: logger}
	d.db.Store(db)

	d.migrateOnFreshFn = func(ctx context.Context, fn func(context.Context, *gorm.DB) error) error {
		tempDB, err := oracleconn.Open(dsn, newGormLogger(logger))
		if err != nil {
			return err
		}
		defer oracleconn.Close(tempDB, logger)
		return fn(ctx, tempDB)
	}

	d.refreshPoolFn = func(ctx context.Context) error {
		newDB, err := oracleconn.Open(dsn, newGormLogger(logger))
		if err != nil {
			return fmt.Errorf("failed to open fresh oracle runtime pool: %w", err)
		}
		if err := oracleconn.ApplyPoolTuning(newDB, config); err != nil {
			oracleconn.Close(newDB, logger)
			return err
		}
		RegisterVaultCallbacks(newDB)
		oldDB := d.db.Swap(newDB)
		if oldDB != nil {
			oracleconn.Close(oldDB, logger)
		}
		return nil
	}

	logger.Info("configstore: encrypting plaintext rows if encryption is enabled")
	if err := d.EncryptPlaintextRows(ctx); err != nil {
		oracleconn.Close(db, logger)
		return nil, fmt.Errorf("failed to encrypt plaintext rows: %w", err)
	}
	logger.Info("configstore: oracle config store ready")
	return d, nil
}
