package logstore

import (
	"context"
	"testing"
	"time"

	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

// Regression: MAX(timestamp) comes back as text on SQLite, which used to make
// GetOverviewDashboard fail (HTTP 500) as soon as at least one prompt log existed.
func TestBrowserAIOverviewDashboardWithLogsOnSQLite(t *testing.T) {
	db, err := gorm.Open(sqlite.Open("file:overview_sqlite?mode=memory&cache=shared"), &gorm.Config{})
	if err != nil {
		t.Fatal(err)
	}
	m := NewBrowserAIManager(db)
	if err := m.AutoMigrate(context.Background()); err != nil {
		t.Fatal(err)
	}
	ts := time.Now().UTC().Add(-time.Minute)
	if err := db.Create(&BrowserAILog{ID: "ovw-1", Timestamp: ts, Platform: "chatgpt", Action: "blocked", RiskScore: 80}).Error; err != nil {
		t.Fatal(err)
	}
	for _, w := range []string{"", "24h", "7d", "30d"} {
		out, err := m.GetOverviewDashboard(context.Background(), w, "", 0)
		if err != nil {
			t.Fatalf("window %q: %v", w, err)
		}
		if out.Total != 1 || out.Blocked != 1 {
			t.Fatalf("window %q: total=%d blocked=%d", w, out.Total, out.Blocked)
		}
		if out.LastActivityAt == nil || out.LastActivityAt.Sub(ts).Abs() > time.Second {
			t.Fatalf("window %q: LastActivityAt=%v want ~%v", w, out.LastActivityAt, ts)
		}
	}
}
