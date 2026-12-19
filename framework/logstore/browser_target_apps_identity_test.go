package logstore

import (
	"context"
	"path/filepath"
	"reflect"
	"testing"

	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

func TestTargetAppDesktopIdentities(t *testing.T) {
	db, err := gorm.Open(sqlite.Open(filepath.Join(t.TempDir(), "apps.db")), &gorm.Config{})
	if err != nil {
		t.Fatal(err)
	}
	m := NewBrowserAIManager(db)
	ctx := context.Background()
	app := &BrowserTargetApp{Name: "Example", Domain: "example.ai", WindowsExes: []string{"Example.EXE", "example.exe"}, MacBundleIDs: []string{"Com.Example.App"}}
	if err := m.CreateTargetApp(ctx, app); err != nil {
		t.Fatal(err)
	}
	got, err := m.GetTargetApp(ctx, app.ID)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(got.WindowsExes, []string{"example.exe"}) || !reflect.DeepEqual(got.MacBundleIDs, []string{"com.example.app"}) {
		t.Fatalf("unexpected identities: %+v", got)
	}
	if err := m.UpdateTargetApp(ctx, app.ID, map[string]any{"windows_exes": []any{"New.exe"}, "mac_bundle_ids": []any{}}); err != nil {
		t.Fatal(err)
	}
	got, err = m.GetTargetApp(ctx, app.ID)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(got.WindowsExes, []string{"new.exe"}) || len(got.MacBundleIDs) != 0 {
		t.Fatalf("unexpected updated identities: %+v", got)
	}
	if err := m.UpdateTargetApp(ctx, app.ID, map[string]any{"windows_exes": []any{"../bad.exe"}}); err == nil {
		t.Fatal("accepted invalid executable")
	}
}
