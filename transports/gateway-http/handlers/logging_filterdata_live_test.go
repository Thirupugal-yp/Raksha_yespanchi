package handlers

import (
	"testing"

	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/plugins/logging"
)

func TestKeepLiveKeyPairsDropsDeletedEntities(t *testing.T) {
	live := map[string]string{
		"live-team": "Engineering",
	}
	got := keepLiveKeyPairs([]logging.KeyPair{
		{ID: "live-team", Name: "old engineering"},
		{ID: "deleted-team", Name: "e2e-modes-team-1"},
		{ID: "", Name: "blank"},
		{ID: "live-team", Name: "duplicate"},
	}, live)

	if len(got) != 1 {
		t.Fatalf("expected 1 live pair, got %#v", got)
	}
	if got[0].ID != "live-team" || got[0].Name != "Engineering" {
		t.Fatalf("expected live name to replace the log name, got %#v", got[0])
	}
}

func TestVirtualKeyFilterOptionsRespectDeletedKeySetting(t *testing.T) {
	pairs := []logging.KeyPair{
		{ID: "live", Name: "old current name"},
		{ID: "deleted", Name: "previously deleted key"},
	}
	redacted := map[string]tables.TableVirtualKey{
		"live": {ID: "live", Name: "current name"},
	}

	shown := virtualKeyFilterOptions(pairs, redacted, false)
	if len(shown) != 2 {
		t.Fatalf("with deleted-key hiding off, expected both keys, got %#v", shown)
	}
	if shown[0].Name != "current name" || shown[1].ID != "deleted" || shown[1].Name != "previously deleted key" {
		t.Fatalf("expected current key name and historical deleted key name, got %#v", shown)
	}

	hidden := virtualKeyFilterOptions(pairs, redacted, true)
	if len(hidden) != 1 || hidden[0].ID != "live" || hidden[0].Name != "current name" {
		t.Fatalf("with deleted-key hiding on, expected only the current key, got %#v", hidden)
	}
}
