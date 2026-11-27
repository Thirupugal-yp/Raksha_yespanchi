package logstore

import "testing"

func TestExpandUserScopeFilterIDsAddsEmailUsername(t *testing.T) {
	got := ExpandUserScopeFilterIDs([]string{"user-1"}, func(id string) (string, string) {
		if id == "user-1" {
			return "alice@corp.com", "alice"
		}
		return "", ""
	})
	want := map[string]bool{"user-1": true, "alice@corp.com": true, "alice": true}
	if len(got) != 3 {
		t.Fatalf("got %v want 3 ids", got)
	}
	for _, id := range got {
		if !want[id] {
			t.Fatalf("unexpected id %q in %v", id, got)
		}
	}
}

func TestMatchGovernanceScopeFilterUserAliases(t *testing.T) {
	ids := []string{"user-1", "alice@corp.com"}
	if !MatchGovernanceScopeFilter(ScopeUser, "alice@corp.com", ScopeUser, ids) {
		t.Fatal("expected email-scoped row to match UUID+email filter list")
	}
	if MatchGovernanceScopeFilter(ScopeUser, "other@corp.com", ScopeUser, ids) {
		t.Fatal("foreign email must not match")
	}
}
