package objectstore

import (
	"bytes"
	"context"
	"testing"

	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
)

func TestDBStoreRoundTrip(t *testing.T) {
	db, err := gorm.Open(sqlite.Open("file:objstore?mode=memory&cache=shared"), &gorm.Config{})
	if err != nil {
		t.Fatal(err)
	}
	s := NewDBStore(db)
	ctx := context.Background()
	big := bytes.Repeat([]byte{0, 7, 255}, 500_000)

	for k, v := range map[string][]byte{"lib/u_1/a/content.bin": big, "lib/u_1/a/metadata.json": []byte(`{"n":1}`), "lib/u%1/b/content.bin": []byte("x"), "other/z": []byte("z")} {
		if err := s.Put(ctx, k, v, map[string]string{"owner": "u"}); err != nil {
			t.Fatalf("put %s: %v", k, err)
		}
	}
	if got, err := s.Get(ctx, "lib/u_1/a/content.bin"); err != nil || !bytes.Equal(got, big) {
		t.Fatalf("get mismatch err=%v len=%d", err, len(got))
	}
	list, err := s.ListByPrefix(ctx, "lib/u_1/")
	if err != nil || len(list) != 2 {
		t.Fatalf("prefix with underscore must be literal: got %d err=%v", len(list), err)
	}
	if list, _ = s.ListByPrefix(ctx, "lib/u%1/"); len(list) != 1 {
		t.Fatalf("prefix with percent must be literal: got %d", len(list))
	}
	if err := s.DeleteBatch(ctx, []string{"lib/u_1/a/content.bin", "lib/u_1/a/metadata.json"}); err != nil {
		t.Fatal(err)
	}
	if _, err := s.Get(ctx, "lib/u_1/a/content.bin"); err == nil {
		t.Fatal("expected not found after delete")
	}
	if err := s.Put(ctx, "k", []byte("1"), nil); err != nil {
		t.Fatal(err)
	}
	if err := s.Put(ctx, "k", []byte("2"), nil); err != nil { // replace
		t.Fatal(err)
	}
	if got, _ := s.Get(ctx, "k"); string(got) != "2" {
		t.Fatalf("replace failed: %q", got)
	}
}
