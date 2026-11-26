package handlers

import (
	"context"
	"encoding/json"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/encrypt"
	"github.com/redis/go-redis/v9"
)

const (
	authCacheSessionKeyPrefix  = "authcache:sess:"
	authCacheUserSessKeyPrefix = "authcache:user_sess:"
	authCacheLockoutKeyPrefix  = "authcache:lock:"
	authCacheEpochKey          = "authcache:session_epoch"
)

// SessionCacheEntry holds validated session and user data in memory for instant lookup.
type SessionCacheEntry struct {
	Session          *tables.SessionsTable `json:"session"`
	User             *tables.TableUser     `json:"user,omitempty"`
	IsBootstrapAdmin bool                  `json:"is_bootstrap_admin"`
	Epoch            int64                 `json:"epoch,omitempty"`
	CachedAt         time.Time             `json:"cached_at"`
	ExpiresAt        time.Time             `json:"expires_at"`
}

// LockoutCacheEntry stores account lockout status in memory.
type LockoutCacheEntry struct {
	LockedUntil time.Time
}

// AuthCache provides dual-layer (In-Memory + Optional Redis) caching for sessions and lockouts.
// By default, it operates entirely in RAM using thread-safe sync.RWMutex with zero external dependencies
// and sub-microsecond latency. When REDIS_URL or REDIS_ADDR is configured, it automatically syncs with Redis.
type AuthCache struct {
	mu          sync.RWMutex
	sessions    map[string]*SessionCacheEntry
	lockouts    map[string]*LockoutCacheEntry
	redisClient *redis.Client
	hasRedis    bool
}

var (
	globalAuthCache     *AuthCache
	globalAuthCacheOnce sync.Once
)

// GetAuthCache returns the singleton instance of AuthCache.
func GetAuthCache() *AuthCache {
	globalAuthCacheOnce.Do(func() {
		ac := &AuthCache{
			sessions: make(map[string]*SessionCacheEntry),
			lockouts: make(map[string]*LockoutCacheEntry),
		}

		// Check for optional Redis connection
		redisAddr := strings.TrimSpace(os.Getenv("REDIS_ADDR"))
		redisURL := strings.TrimSpace(os.Getenv("REDIS_URL"))
		if redisURL != "" {
			opt, err := redis.ParseURL(redisURL)
			if err == nil {
				opt.DialTimeout = 2 * time.Second
				opt.ReadTimeout = 1 * time.Second
				opt.WriteTimeout = 1 * time.Second
				rdb := redis.NewClient(opt)
				ctx, cancel := context.WithTimeout(context.Background(), 1*time.Second)
				if err := rdb.Ping(ctx).Err(); err == nil {
					ac.redisClient = rdb
					ac.hasRedis = true
				}
				cancel()
			}
		} else if redisAddr != "" {
			rdb := redis.NewClient(&redis.Options{
				Addr:         redisAddr,
				Password:     strings.TrimSpace(os.Getenv("REDIS_PASSWORD")),
				DB:           0,
				DialTimeout:  2 * time.Second,
				ReadTimeout:  1 * time.Second,
				WriteTimeout: 1 * time.Second,
			})
			ctx, cancel := context.WithTimeout(context.Background(), 1*time.Second)
			if err := rdb.Ping(ctx).Err(); err == nil {
				ac.redisClient = rdb
				ac.hasRedis = true
			}
			cancel()
		}

		// Run periodic in-memory garbage collector to evict expired items
		go ac.startJanitor(1 * time.Minute)

		globalAuthCache = ac
	})
	return globalAuthCache
}

func (c *AuthCache) startJanitor(interval time.Duration) {
	ticker := time.NewTicker(interval)
	for range ticker.C {
		now := time.Now()
		c.mu.Lock()
		for k, v := range c.sessions {
			if now.After(v.ExpiresAt) {
				delete(c.sessions, k)
			}
		}
		for k, v := range c.lockouts {
			if now.After(v.LockedUntil) {
				delete(c.lockouts, k)
			}
		}
		c.mu.Unlock()
	}
}

func (c *AuthCache) redisCtx() (context.Context, context.CancelFunc) {
	return context.WithTimeout(context.Background(), 500*time.Millisecond)
}

func (c *AuthCache) currentEpoch(ctx context.Context) int64 {
	if !c.hasRedis || c.redisClient == nil {
		return 0
	}
	val, err := c.redisClient.Get(ctx, authCacheEpochKey).Int64()
	if err != nil {
		return 0
	}
	return val
}

func sanitizedSessionCopy(sess *tables.SessionsTable) *tables.SessionsTable {
	if sess == nil {
		return nil
	}
	copied := *sess
	copied.Token = ""
	return &copied
}

func sanitizedUserCopy(user *tables.TableUser) *tables.TableUser {
	if user == nil {
		return nil
	}
	copied := *user
	copied.Password = ""
	return &copied
}

// GetSession retrieves a cached session if it exists and has not expired.
func (c *AuthCache) GetSession(token string) (*SessionCacheEntry, bool) {
	if token == "" {
		return nil, false
	}
	if c.hasRedis && c.redisClient != nil {
		ctx, cancel := c.redisCtx()
		defer cancel()
		tokenHash := encrypt.HashSHA256(token)
		raw, err := c.redisClient.Get(ctx, authCacheSessionKeyPrefix+tokenHash).Bytes()
		if err == nil && len(raw) > 0 {
			var entry SessionCacheEntry
			if jsonErr := json.Unmarshal(raw, &entry); jsonErr == nil && entry.Session != nil {
				if time.Now().Before(entry.ExpiresAt) && entry.Epoch == c.currentEpoch(ctx) {
					return &entry, true
				}
				_ = c.redisClient.Del(ctx, authCacheSessionKeyPrefix+tokenHash).Err()
			}
		}
		return nil, false
	}

	c.mu.RLock()
	entry, ok := c.sessions[token]
	c.mu.RUnlock()

	if ok && entry != nil {
		if time.Now().Before(entry.ExpiresAt) {
			return entry, true
		}
		// Expired
		c.mu.Lock()
		delete(c.sessions, token)
		c.mu.Unlock()
	}
	return nil, false
}

// SetSession stores a validated session in memory (or Redis when configured) with a specified TTL.
func (c *AuthCache) SetSession(token string, sess *tables.SessionsTable, user *tables.TableUser, isBootstrap bool, ttl time.Duration) {
	if token == "" || sess == nil || ttl <= 0 {
		return
	}
	now := time.Now()
	expiresAt := now.Add(ttl)
	if !sess.ExpiresAt.IsZero() && sess.ExpiresAt.Before(expiresAt) {
		expiresAt = sess.ExpiresAt
	}
	remaining := time.Until(expiresAt)
	if remaining <= 0 {
		return
	}

	if c.hasRedis && c.redisClient != nil {
		ctx, cancel := c.redisCtx()
		defer cancel()
		entry := &SessionCacheEntry{
			Session:          sanitizedSessionCopy(sess),
			User:             sanitizedUserCopy(user),
			IsBootstrapAdmin: isBootstrap,
			Epoch:            c.currentEpoch(ctx),
			CachedAt:         now,
			ExpiresAt:        expiresAt,
		}
		if payload, err := json.Marshal(entry); err == nil {
			tokenHash := encrypt.HashSHA256(token)
			_ = c.redisClient.Set(ctx, authCacheSessionKeyPrefix+tokenHash, payload, remaining).Err()
			if userKey := strings.ToLower(strings.TrimSpace(sess.Username)); userKey != "" {
				setKey := authCacheUserSessKeyPrefix + userKey
				_ = c.redisClient.SAdd(ctx, setKey, tokenHash).Err()
				_ = c.redisClient.Expire(ctx, setKey, remaining+5*time.Minute).Err()
			}
		}
		return
	}

	entry := &SessionCacheEntry{
		Session:          sess,
		User:             user,
		IsBootstrapAdmin: isBootstrap,
		CachedAt:         now,
		ExpiresAt:        expiresAt,
	}

	c.mu.Lock()
	c.sessions[token] = entry
	c.mu.Unlock()
}

// InvalidateSession removes a session immediately (e.g. on logout).
func (c *AuthCache) InvalidateSession(token string) {
	if token == "" {
		return
	}
	c.mu.Lock()
	delete(c.sessions, token)
	c.mu.Unlock()

	if c.hasRedis && c.redisClient != nil {
		ctx, cancel := c.redisCtx()
		defer cancel()
		_ = c.redisClient.Del(ctx, authCacheSessionKeyPrefix+encrypt.HashSHA256(token)).Err()
	}
}

// InvalidateUserSessions removes all active cached sessions for a given username (e.g. on block/password change).
func (c *AuthCache) InvalidateUserSessions(username string) {
	username = strings.TrimSpace(username)
	if username == "" {
		return
	}
	c.mu.Lock()
	for token, entry := range c.sessions {
		if entry != nil && entry.Session != nil && strings.EqualFold(entry.Session.Username, username) {
			delete(c.sessions, token)
		}
	}
	c.mu.Unlock()

	if c.hasRedis && c.redisClient != nil {
		ctx, cancel := c.redisCtx()
		defer cancel()
		setKey := authCacheUserSessKeyPrefix + strings.ToLower(username)
		hashes, err := c.redisClient.SMembers(ctx, setKey).Result()
		if err == nil && len(hashes) > 0 {
			keys := make([]string, 0, len(hashes)+1)
			for _, h := range hashes {
				if h != "" {
					keys = append(keys, authCacheSessionKeyPrefix+h)
				}
			}
			keys = append(keys, setKey)
			_ = c.redisClient.Del(ctx, keys...).Err()
		} else {
			_ = c.redisClient.Del(ctx, setKey).Err()
		}
	}
}

// FlushSessions clears all cached sessions (e.g. after DB FlushSessions).
func (c *AuthCache) FlushSessions() {
	c.mu.Lock()
	c.sessions = make(map[string]*SessionCacheEntry)
	c.mu.Unlock()

	if c.hasRedis && c.redisClient != nil {
		ctx, cancel := c.redisCtx()
		defer cancel()
		_ = c.redisClient.Incr(ctx, authCacheEpochKey).Err()
	}
}

// GetLockout checks if an identifier is locked.
func (c *AuthCache) GetLockout(usernameKey string) (locked bool, retryAfter time.Duration, found bool) {
	if usernameKey == "" {
		return false, 0, false
	}
	if c.hasRedis && c.redisClient != nil {
		ctx, cancel := c.redisCtx()
		defer cancel()
		val, err := c.redisClient.Get(ctx, authCacheLockoutKeyPrefix+usernameKey).Result()
		if err == nil && val != "" {
			if untilUnixNano, parseErr := strconv.ParseInt(val, 10, 64); parseErr == nil {
				until := time.Unix(0, untilUnixNano)
				if time.Now().Before(until) {
					return true, time.Until(until), true
				}
				_ = c.redisClient.Del(ctx, authCacheLockoutKeyPrefix+usernameKey).Err()
				return false, 0, true
			}
		}
		return false, 0, false
	}

	c.mu.RLock()
	entry, ok := c.lockouts[usernameKey]
	c.mu.RUnlock()

	if ok && entry != nil {
		now := time.Now()
		if now.Before(entry.LockedUntil) {
			return true, time.Until(entry.LockedUntil), true
		}
		// Expired
		c.mu.Lock()
		delete(c.lockouts, usernameKey)
		c.mu.Unlock()
		return false, 0, true
	}
	return false, 0, false
}

// SetLockout marks an account as locked until the given timestamp.
func (c *AuthCache) SetLockout(usernameKey string, lockedUntil time.Time) {
	if usernameKey == "" {
		return
	}
	c.mu.Lock()
	c.lockouts[usernameKey] = &LockoutCacheEntry{LockedUntil: lockedUntil}
	c.mu.Unlock()

	if c.hasRedis && c.redisClient != nil {
		ttl := time.Until(lockedUntil)
		if ttl > 0 {
			ctx, cancel := c.redisCtx()
			defer cancel()
			_ = c.redisClient.Set(ctx, authCacheLockoutKeyPrefix+usernameKey, strconv.FormatInt(lockedUntil.UnixNano(), 10), ttl).Err()
		}
	}
}

// ClearLockout removes the lockout immediately.
func (c *AuthCache) ClearLockout(usernameKey string) {
	if usernameKey == "" {
		return
	}
	c.mu.Lock()
	delete(c.lockouts, usernameKey)
	c.mu.Unlock()

	if c.hasRedis && c.redisClient != nil {
		ctx, cancel := c.redisCtx()
		defer cancel()
		_ = c.redisClient.Del(ctx, authCacheLockoutKeyPrefix+usernameKey).Err()
	}
}
