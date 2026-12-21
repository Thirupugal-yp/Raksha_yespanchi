package handlers

import (
	"testing"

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
