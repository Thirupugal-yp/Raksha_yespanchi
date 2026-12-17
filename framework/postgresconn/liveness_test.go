package postgresconn

import (
	"context"
	"database/sql/driver"
	"errors"
	"testing"
	"time"
)

func TestLivenessDropsDeadConnections(t *testing.T) {
	l := &liveness{}
	ctx := context.Background()
	old := time.Now().Add(-time.Hour).UnixNano()
	pings := 0
	ok := func(context.Context) error { pings++; return nil }
	hang := func(ctx context.Context) error { pings++; <-ctx.Done(); return ctx.Err() }

	busy := map[string]any{livenessKey: time.Now().UnixNano()}
	if err := l.check(ctx, busy, ok); err != nil || pings != 0 {
		t.Fatalf("a connection in use must not be pinged: %v, %d pings", err, pings)
	}
	idle := map[string]any{livenessKey: old}
	if err := l.check(ctx, idle, ok); err != nil || pings != 1 {
		t.Fatalf("idle connection: %v, %d pings", err, pings)
	}

	start := time.Now()
	if err := l.check(ctx, map[string]any{livenessKey: old}, hang); !errors.Is(err, driver.ErrBadConn) {
		t.Fatalf("dead connection kept: %v", err)
	}
	if took := time.Since(start); took > livenessTimeout+time.Second {
		t.Fatalf("waited %s for a dead connection", took)
	}
	pings = 0
	if err := l.check(ctx, map[string]any{livenessKey: old}, hang); !errors.Is(err, driver.ErrBadConn) || pings != 0 {
		t.Fatalf("second dead connection must be dropped at once: %v, %d pings", err, pings)
	}
	if err := l.check(ctx, busy, ok); err != nil {
		t.Fatalf("a connection used after the outage was dropped: %v", err)
	}
}

func TestLivenessKeepsConnectionsWhenOnlyTheCallerGaveUp(t *testing.T) {
	l := &liveness{}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	old := map[string]any{livenessKey: time.Now().Add(-time.Hour).UnixNano()}
	_ = l.check(ctx, old, func(ctx context.Context) error { return ctx.Err() })
	if l.deadBefore.Load() != 0 {
		t.Fatal("a cancelled request must not condemn the pool")
	}
}
