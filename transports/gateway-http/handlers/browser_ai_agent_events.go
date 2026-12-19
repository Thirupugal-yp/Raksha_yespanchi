package handlers

import (
	"strings"
	"sync"
	"time"

	"github.com/bytedance/sonic"
	"github.com/valyala/fasthttp"
)

const (
	guardEventUninstall = "uninstall"
	guardEventRebuild   = "rebuild"
	guardEventPause     = "pause"
	guardEventResume    = "resume"
	// guardEventPolicy tells every Guard that Target Websites, rules, or data
	// governance controls changed, so it re-pulls them instead of waiting for its poll.
	guardEventPolicy = "policy"

	// guardCommandWait stays under common reverse-proxy read timeouts (60s).
	// Deploy: reverse proxy / ALB idle|read timeout must be ≥ 45s so the chain is
	// server 25s < client ~35s < proxy 45–60s.
	guardCommandWait = 25 * time.Second

	// Coalesce bulk admin writes (rule import, multi-target edits) into one fleet wake.
	policyBroadcastDebounce = 3 * time.Second
)

// guardEventHub wakes Guards parked on /agents/wait-command so admin actions (remote
// uninstall, Rebuild & Publish) reach laptops in about a second instead of on the next
// 30s heartbeat. Heartbeat stays the source of truth; an event only triggers one early.
type guardEventHub struct {
	mu      sync.Mutex
	waiters map[string]map[chan string]struct{}
}

var guardEvents = &guardEventHub{waiters: map[string]map[chan string]struct{}{}}

var (
	policyBroadcastMu    sync.Mutex
	policyBroadcastTimer *time.Timer
)

func (g *guardEventHub) subscribe(agentID string) chan string {
	ch := make(chan string, 1)
	g.mu.Lock()
	if g.waiters[agentID] == nil {
		g.waiters[agentID] = map[chan string]struct{}{}
	}
	g.waiters[agentID][ch] = struct{}{}
	g.mu.Unlock()
	return ch
}

func (g *guardEventHub) unsubscribe(agentID string, ch chan string) {
	g.mu.Lock()
	if set := g.waiters[agentID]; set != nil {
		delete(set, ch)
		if len(set) == 0 {
			delete(g.waiters, agentID)
		}
	}
	g.mu.Unlock()
}

func (g *guardEventHub) notify(agentID, event string) {
	g.mu.Lock()
	defer g.mu.Unlock()
	for ch := range g.waiters[agentID] {
		select {
		case ch <- event:
		default:
		}
	}
}

func (g *guardEventHub) broadcast(event string) {
	g.mu.Lock()
	defer g.mu.Unlock()
	for _, set := range g.waiters {
		for ch := range set {
			select {
			case ch <- event:
			default:
			}
		}
	}
}

// schedulePolicyBroadcast coalesces rapid admin writes into one fleet-wide wake.
func schedulePolicyBroadcast() {
	policyBroadcastMu.Lock()
	defer policyBroadcastMu.Unlock()
	if policyBroadcastTimer != nil {
		policyBroadcastTimer.Stop()
	}
	policyBroadcastTimer = time.AfterFunc(policyBroadcastDebounce, func() {
		guardEvents.broadcast(guardEventPolicy)
		policyBroadcastMu.Lock()
		policyBroadcastTimer = nil
		policyBroadcastMu.Unlock()
	})
}

// withPolicyBroadcast wraps an admin write handler (rules, targets, controls) and wakes
// every Guard after a successful change (debounced), so laptops apply it quickly without
// a full-fleet stampede on every row of a bulk import.
func withPolicyBroadcast(next fasthttp.RequestHandler) fasthttp.RequestHandler {
	return func(ctx *fasthttp.RequestCtx) {
		next(ctx)
		if status := ctx.Response.StatusCode(); status >= 200 && status < 300 {
			schedulePolicyBroadcast()
		}
	}
}

// agentWaitCommand long-polls until an admin action targets this Guard (or the fleet),
// returning {"event": "uninstall"|"rebuild"} — or {"event": ""} after guardCommandWait.
// Rate limit: middleware isGuardSyncRateLimited (not intercept verifyGuardSecurity).
func (h *BrowserAIHandler) agentWaitCommand(ctx *fasthttp.RequestCtx) {
	var req struct {
		AgentID string `json:"agent_id"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil || strings.TrimSpace(req.AgentID) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "agent_id is required")
		return
	}
	agentID := strings.TrimSpace(req.AgentID)

	ch := guardEvents.subscribe(agentID)
	defer guardEvents.unsubscribe(agentID, ch)

	h.ensureDB(ctx)
	if h.manager != nil {
		if agent, err := h.manager.GetAgent(ctx, agentID); err == nil && remoteUninstallAuthorized(agent, time.Now()) {
			SendJSON(ctx, map[string]any{"event": guardEventUninstall})
			return
		}
	}

	timer := time.NewTimer(guardCommandWait)
	defer timer.Stop()
	select {
	case event := <-ch:
		SendJSON(ctx, map[string]any{"event": event})
	case <-timer.C:
		SendJSON(ctx, map[string]any{"event": ""})
	case <-ctx.Done():
		// Proxy/client aborted — still emit empty event so the agent reconnects
		// immediately instead of waiting out its full HTTP timeout.
		SendJSON(ctx, map[string]any{"event": ""})
	}
}
