package postgresconn

import (
	"context"
	"database/sql/driver"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/stdlib"
)

const (
	livenessIdle    = time.Second
	livenessTimeout = 2 * time.Second
	livenessKey     = "gateway.last_used"
)

// liveness finds pooled connections that died silently: the machine slept, the network changed,
// or a firewall dropped the flow. pgx pings a reused connection too, but with the caller's
// context; without a deadline that ping hangs for minutes and takes the whole pool with it.
type liveness struct {
	deadBefore atomic.Int64 // unix nanos: connections last used before this moment are gone
}

func livenessOptions() []stdlib.OptionOpenDB {
	l := &liveness{}
	return []stdlib.OptionOpenDB{
		stdlib.OptionShouldPing(func(context.Context, stdlib.ShouldPingParams) bool { return false }),
		stdlib.OptionResetSession(func(ctx context.Context, conn *pgx.Conn) error {
			return l.check(ctx, conn.PgConn().CustomData(), conn.PgConn().Ping)
		}),
	}
}

func (l *liveness) check(ctx context.Context, data map[string]any, ping func(context.Context) error) error {
	// Wall clock: the monotonic clock stands still while a laptop sleeps.
	now := time.Now().UnixNano()
	last, _ := data[livenessKey].(int64)
	if last != 0 && last < l.deadBefore.Load() {
		return driver.ErrBadConn
	}
	if last == 0 || now-last > int64(livenessIdle) {
		pingCtx, cancel := context.WithTimeout(ctx, livenessTimeout)
		defer cancel()
		if err := ping(pingCtx); err != nil {
			if ctx.Err() == nil {
				// Its neighbours idled through the same outage: drop them without waiting again.
				l.deadBefore.Store(now - int64(livenessIdle))
			}
			return driver.ErrBadConn
		}
	}
	data[livenessKey] = time.Now().UnixNano()
	return nil
}
