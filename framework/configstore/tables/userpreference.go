package tables

import "time"

// TableUserPreference stores one per-user UI preference (language, timezone, theme, table
// columns, sidebar state, ...) so a user's settings follow them across browsers and devices.
// Username + PrefKey form the primary key; Value is an opaque string (usually JSON).
type TableUserPreference struct {
	Username  string    `gorm:"primaryKey;type:varchar(191);not null" json:"username"`
	PrefKey   string    `gorm:"column:pref_key;primaryKey;type:varchar(100);not null" json:"key"`
	Value     string    `gorm:"type:text" json:"value"`
	UpdatedAt time.Time `json:"updated_at"`
}

// TableName returns the backing table name.
func (TableUserPreference) TableName() string { return "user_preferences" }
