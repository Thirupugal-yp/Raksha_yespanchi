package handlers

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/logstore"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/valyala/fasthttp"
)

type cleanupTestStore struct {
	logstore.LogStore
	fail  bool
	calls int
}

func (s *cleanupTestStore) DeleteLogsBatch(_ context.Context, _ time.Time, _ int) (int64, error) {
	s.calls++
	if s.fail {
		return 0, errors.New("store unavailable")
	}
	return 3, nil
}

func TestLogCleanupReportsFailuresAndRejectsInvalidInput(t *testing.T) {
	if logger == nil {
		SetLogger(noopHandlersLogger{})
	}
	for _, tc := range []struct {
		name   string
		body   string
		fail   bool
		status int
		calls  int
	}{
		{"success", `{"retention_days":30}`, false, 200, 1},
		{"store failure", `{"retention_days":30}`, true, 500, 1},
		{"negative", `{"retention_days":-1}`, false, 400, 0},
		{"malformed", `{`, false, 400, 0},
		{"disabled", `{"retention_days":0}`, false, 200, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			store := &cleanupTestStore{fail: tc.fail}
			h := &LoggingHandler{config: &lib.Config{LogsStore: store, ClientConfig: &configstore.ClientConfig{LogRetentionDays: 30}}}
			ctx := &fasthttp.RequestCtx{}
			ctx.Request.SetBodyString(tc.body)
			h.triggerLogCleanup(ctx)
			if ctx.Response.StatusCode() != tc.status || store.calls != tc.calls {
				t.Fatalf("status = %d, calls = %d, want %d, %d", ctx.Response.StatusCode(), store.calls, tc.status, tc.calls)
			}
		})
	}
}
