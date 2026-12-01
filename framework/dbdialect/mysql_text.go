package dbdialect

import (
	"fmt"
	"strings"

	"gorm.io/gorm"
)

// MySQLTextColumn describes one `gorm:"type:text"` string column that must be
// widened to LONGTEXT on MySQL/MariaDB.
type MySQLTextColumn struct {
	Table   string
	Column  string
	NotNull bool
}

// MySQLTextColumnsOf returns every `type:text` string column declared on the
// given GORM model. Parse-only: it does not touch the database.
func MySQLTextColumnsOf(tx *gorm.DB, model any) ([]MySQLTextColumn, error) {
	stmt := &gorm.Statement{DB: tx}
	if err := stmt.Parse(model); err != nil {
		return nil, fmt.Errorf("parse %T: %w", model, err)
	}
	var cols []MySQLTextColumn
	for _, field := range stmt.Schema.Fields {
		if field.DBName == "" || !strings.EqualFold(field.TagSettings["TYPE"], "text") {
			continue
		}
		cols = append(cols, MySQLTextColumn{
			Table:   stmt.Schema.Table,
			Column:  field.DBName,
			NotNull: field.NotNull,
		})
	}
	return cols, nil
}

// MySQLWidenToLongtextSQL builds the ALTER statement that widens one column to LONGTEXT.
// Nullability is preserved so the widen never changes which rows are accepted.
func MySQLWidenToLongtextSQL(col MySQLTextColumn) string {
	nullability := "NULL"
	if col.NotNull {
		nullability = "NOT NULL"
	}
	return fmt.Sprintf("ALTER TABLE `%s` MODIFY `%s` LONGTEXT %s", col.Table, col.Column, nullability)
}

// WidenMySQLTextColumns converts every `type:text` column of the given models to
// LONGTEXT on MySQL/MariaDB. TEXT caps at 64 KB, so larger LLM request/response
// payloads, tool calls, or attachments are rejected (strict mode) or silently
// truncated (non-strict). It is a no-op on other dialects, skips tables or
// columns that do not exist yet, and skips columns that are already LONGTEXT.
func WidenMySQLTextColumns(tx *gorm.DB, models ...any) error {
	if tx == nil || tx.Dialector == nil || tx.Dialector.Name() != "mysql" {
		return nil
	}
	for _, model := range models {
		cols, err := MySQLTextColumnsOf(tx, model)
		if err != nil {
			return err
		}
		for _, col := range cols {
			var dataType string
			err := tx.Raw(
				`SELECT DATA_TYPE FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = ? AND column_name = ?`,
				col.Table, col.Column,
			).Scan(&dataType).Error
			if err != nil {
				return fmt.Errorf("inspect %s.%s: %w", col.Table, col.Column, err)
			}
			if dataType == "" || strings.EqualFold(dataType, "longtext") {
				continue
			}
			if err := SafeExec(tx, MySQLWidenToLongtextSQL(col)).Error; err != nil {
				return fmt.Errorf("widen %s.%s to LONGTEXT: %w", col.Table, col.Column, err)
			}
		}
	}
	return nil
}
