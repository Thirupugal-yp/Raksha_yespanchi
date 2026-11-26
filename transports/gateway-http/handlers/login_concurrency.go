package handlers

import (
	"hash/fnv"
	"slices"
	"sync"
	"time"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/valyala/fasthttp"
)

// Login counters are read, checked and written back in separate store calls. Without
// serialization, a burst of parallel requests all read the same count and every one of
// them gets a password guess, so "3 attempts" or "30 per IP" stop meaning anything.
//
// Striped mutexes make each counter update a single step per key on this node, and the
// per-IP in-flight count makes attempts that have not finished yet count against the cap.
// Account and IP stripes are separate arrays and are always taken account-first, so they
// can never deadlock against each other.

const loginLockStripes = 256

var (
	loginAccountStripes [loginLockStripes]sync.Mutex
	loginIPStripes      [loginLockStripes]sync.Mutex

	loginIPInflightMu sync.Mutex
	loginIPInflight   = make(map[string]int)
)

// loginIPInflightRetry is the wait suggested when the cap is reached only by attempts
// that are still running; they finish within a bcrypt compare or two.
const loginIPInflightRetry = 5 * time.Second

func loginStripe(key string) uint32 {
	h := fnv.New32a()
	_, _ = h.Write([]byte(key))
	return h.Sum32() % loginLockStripes
}

// lockLoginAccount serializes sign-in attempts for one account, so the lockout check,
// the password compare and the failure count happen as one step. The returned release
// func is safe to call more than once.
func lockLoginAccount(username string) func() {
	return lockLoginAccountSet(username)
}

// lockLoginAccountSet serializes attempts across multiple aliases (e.g. login input email
// and canonical username) by locking unique account stripes in deterministic ascending
// order so neither hash collisions nor mixed-identifier logins can deadlock.
func lockLoginAccountSet(identifiers ...string) func() {
	indices := make([]uint32, 0, len(identifiers))
	for _, id := range identifiers {
		key := loginUsernameKey(id)
		if key == "" {
			continue
		}
		idx := loginStripe(key)
		if !slices.Contains(indices, idx) {
			indices = append(indices, idx)
		}
	}
	if len(indices) == 0 {
		return func() {}
	}
	slices.Sort(indices)
	locked := make([]*sync.Mutex, 0, len(indices))
	for _, idx := range indices {
		m := &loginAccountStripes[idx]
		m.Lock()
		locked = append(locked, m)
	}
	var once sync.Once
	return func() {
		once.Do(func() {
			for i := len(locked) - 1; i >= 0; i-- {
				locked[i].Unlock()
			}
		})
	}
}

func lockLoginIP(ip string) func() {
	m := &loginIPStripes[loginStripe(ip)]
	m.Lock()
	return m.Unlock
}

// beginLoginIPAttempt reserves one attempt for the client IP. Failed attempts already
// recorded plus attempts still in flight may not exceed maxLoginAttemptsPerIP. Callers
// must call done once the attempt is finished (after any failure has been recorded).
func beginLoginIPAttempt(store configstore.ConfigStore, ctx *fasthttp.RequestCtx) (blocked bool, retryAfter time.Duration, done func()) {
	noop := func() {}
	ip := clientIPAddress(ctx)
	if ip == "" || store == nil {
		return false, 0, noop
	}
	unlock := lockLoginIP(ip)
	defer unlock()

	if locked, retry := checkLoginIPRateLimit(store, ctx); locked {
		return true, retry, noop
	}

	now := time.Now()
	failed := 0
	retry := loginIPInflightRetry
	if row, _ := store.GetLoginLockout(ctx, loginIPLockoutKey(ip)); row != nil && row.LockedUntil != nil && now.Before(*row.LockedUntil) {
		failed = row.FailedCount
		retry = time.Until(*row.LockedUntil)
	}

	loginIPInflightMu.Lock()
	defer loginIPInflightMu.Unlock()
	if failed+loginIPInflight[ip] >= maxLoginAttemptsPerIP {
		if failed == 0 {
			retry = loginIPInflightRetry
		}
		return true, retry, noop
	}
	loginIPInflight[ip]++

	var once sync.Once
	return false, 0, func() {
		once.Do(func() {
			loginIPInflightMu.Lock()
			defer loginIPInflightMu.Unlock()
			if loginIPInflight[ip] <= 1 {
				delete(loginIPInflight, ip)
			} else {
				loginIPInflight[ip]--
			}
		})
	}
}
