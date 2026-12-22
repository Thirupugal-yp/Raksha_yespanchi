package connectors

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/segmentio/kafka-go"
	"golang.org/x/oauth2"
	"google.golang.org/api/bigquery/v2"
	pubsubapi "google.golang.org/api/pubsub/v1"
)

// TestResult reports whether a connector can reach its destination.
type TestResult struct {
	OK    bool   `json:"ok"`
	Error string `json:"error,omitempty"`
}

type cachedKafkaClient struct {
	fingerprint string
	writer      *kafka.Writer
	wg          sync.WaitGroup
	mu          sync.RWMutex
	closed      bool
}

func (c *cachedKafkaClient) closeWhenIdle() {
	c.mu.Lock()
	c.closed = true
	c.mu.Unlock()
	c.wg.Wait()
	if c.writer != nil {
		_ = c.writer.Close()
	}
}

type cachedBQClient struct {
	fingerprint string
	svc         *bigquery.Service
	projectID   string
	dataset     string
	table       string
}

type cachedPubSubClient struct {
	fingerprint string
	svc         *pubsubapi.Service
	projectID   string
	topic       string
}

// Runtime holds live connector settings loaded from workspace_settings and
// caches persistent transport clients across trace exports.
type Runtime struct {
	mu      sync.RWMutex
	byName  map[string]Settings
	enabled map[string]bool

	clientMu     sync.Mutex
	kafkaClient  *cachedKafkaClient
	bqClient     *cachedBQClient
	pubsubClient *cachedPubSubClient
}

// Default is the process-wide connector runtime.
var Default = &Runtime{
	byName:  make(map[string]Settings),
	enabled: make(map[string]bool),
}

func settingsFingerprint(cfg Settings) string {
	keys := make([]string, 0, len(cfg.Config))
	for k := range cfg.Config {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	var b strings.Builder
	for _, k := range keys {
		b.WriteString(k)
		b.WriteByte('=')
		b.WriteString(cfg.Config[k])
		b.WriteByte('\n')
	}
	return b.String()
}

func (r *Runtime) invalidateClients(names ...string) {
	var staleKafka *cachedKafkaClient
	r.clientMu.Lock()
	if len(names) == 0 {
		staleKafka = r.kafkaClient
		r.kafkaClient = nil
		r.bqClient = nil
		r.pubsubClient = nil
	} else {
		for _, name := range names {
			switch name {
			case "kafka":
				staleKafka = r.kafkaClient
				r.kafkaClient = nil
			case "bigquery":
				r.bqClient = nil
			case "pubsub":
				r.pubsubClient = nil
			}
		}
	}
	r.clientMu.Unlock()
	if staleKafka != nil {
		go staleKafka.closeWhenIdle()
	}
}

func (r *Runtime) acquireKafkaWriter(cfg Settings) (*cachedKafkaClient, error) {
	fp := settingsFingerprint(cfg)
	r.clientMu.Lock()
	if r.kafkaClient != nil && r.kafkaClient.fingerprint == fp {
		c := r.kafkaClient
		c.mu.RLock()
		if !c.closed {
			c.wg.Add(1)
			c.mu.RUnlock()
			r.clientMu.Unlock()
			return c, nil
		}
		c.mu.RUnlock()
	}
	old := r.kafkaClient
	writer, err := kafkaWriter(cfg)
	if err != nil {
		r.clientMu.Unlock()
		return nil, err
	}
	next := &cachedKafkaClient{fingerprint: fp, writer: writer}
	next.wg.Add(1)
	r.kafkaClient = next
	r.clientMu.Unlock()
	if old != nil {
		go old.closeWhenIdle()
	}
	return next, nil
}

func (r *Runtime) getBigQueryClient(ctx context.Context, cfg Settings) (*cachedBQClient, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	fp := settingsFingerprint(cfg)
	r.clientMu.Lock()
	if r.bqClient != nil && r.bqClient.fingerprint == fp {
		c := r.bqClient
		r.clientMu.Unlock()
		return c, nil
	}
	r.clientMu.Unlock()

	svc, projectID, dataset, table, err := bigqueryService(googleClientContext(), cfg)
	if err != nil {
		return nil, err
	}
	next := &cachedBQClient{
		fingerprint: fp,
		svc:         svc,
		projectID:   projectID,
		dataset:     dataset,
		table:       table,
	}
	r.clientMu.Lock()
	r.bqClient = next
	r.clientMu.Unlock()
	return next, nil
}

func (r *Runtime) getPubSubClient(ctx context.Context, cfg Settings) (*cachedPubSubClient, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	fp := settingsFingerprint(cfg)
	r.clientMu.Lock()
	if r.pubsubClient != nil && r.pubsubClient.fingerprint == fp {
		c := r.pubsubClient
		r.clientMu.Unlock()
		return c, nil
	}
	r.clientMu.Unlock()

	svc, projectID, topic, err := pubsubService(googleClientContext(), cfg)
	if err != nil {
		return nil, err
	}
	next := &cachedPubSubClient{
		fingerprint: fp,
		svc:         svc,
		projectID:   projectID,
		topic:       topic,
	}
	r.clientMu.Lock()
	r.pubsubClient = next
	r.clientMu.Unlock()
	return next, nil
}

// ReloadFromStore refreshes connector settings from the workspace DB.
func ReloadFromStore(ctx context.Context, store configstore.WorkspaceStore) error {
	if store == nil {
		Default.mu.Lock()
		Default.byName = make(map[string]Settings)
		Default.enabled = make(map[string]bool)
		Default.mu.Unlock()
		Default.invalidateClients()
		return nil
	}
	loaded := make(map[string]Settings, len(ConnectorNames))
	enabled := make(map[string]bool, len(ConnectorNames))
	for _, name := range ConnectorNames {
		row, err := store.GetWorkspaceSetting(ctx, configstore.WorkspaceSettingConnector(name))
		if err != nil {
			if err == configstore.ErrNotFound {
				continue
			}
			return err
		}
		var payload struct {
			Enabled bool           `json:"enabled"`
			Config  map[string]any `json:"config"`
		}
		if err := json.Unmarshal([]byte(row.Data), &payload); err != nil {
			return fmt.Errorf("parse connector %s: %w", name, err)
		}
		cfg := map[string]string{}
		for k, v := range payload.Config {
			switch tv := v.(type) {
			case string:
				cfg[k] = tv
			case bool:
				cfg[k] = strconv.FormatBool(tv)
			}
		}
		loaded[name] = Settings{Name: name, Enabled: payload.Enabled, Config: cfg}
		enabled[name] = payload.Enabled
	}
	Default.mu.Lock()
	Default.byName = loaded
	Default.enabled = enabled
	Default.mu.Unlock()
	Default.invalidateClients()
	return nil
}

func (r *Runtime) settings(name string) (Settings, bool) {
	r.mu.RLock()
	defer r.mu.RUnlock()
	s, ok := r.byName[name]
	return s, ok
}

// exportTimeout bounds one connector export so a slow destination cannot stall trace completion.
const exportTimeout = 15 * time.Second

// Cached Google clients must not retain a per-export context, which is
// canceled as soon as that export completes. Bound token requests separately.
func googleClientContext() context.Context {
	return context.WithValue(context.Background(), oauth2.HTTPClient, &http.Client{Timeout: exportTimeout})
}

// ExportTrace forwards a completed trace to all enabled connectors and returns the
// joined per-connector errors (export is best-effort; callers only log them).
func (r *Runtime) ExportTrace(ctx context.Context, trace *schemas.Trace) error {
	if trace == nil {
		return nil
	}
	errs := make([]error, len(ConnectorNames))
	var wg sync.WaitGroup
	for i, name := range ConnectorNames {
		cfg, ok := r.settings(name)
		if !ok || !cfg.Enabled {
			continue
		}
		wg.Add(1)
		go func(i int, name string, cfg Settings) {
			defer wg.Done()
			exportCtx, cancel := context.WithTimeout(ctx, exportTimeout)
			defer cancel()
			var err error
			switch name {
			case "datadog":
				err = exportDatadog(exportCtx, cfg, trace)
			case "kafka":
				err = exportKafkaWithRuntime(exportCtx, r, cfg, trace)
			case "bigquery":
				err = exportBigQueryWithRuntime(exportCtx, r, cfg, trace)
			case "pubsub":
				err = exportPubSubWithRuntime(exportCtx, r, cfg, trace)
			case "newrelic":
				err = exportNewRelic(exportCtx, cfg, trace)
			}
			if err != nil {
				errs[i] = fmt.Errorf("%s connector export failed: %w", name, err)
			}
		}(i, name, cfg)
	}
	wg.Wait()
	return errors.Join(errs...)
}

// Test validates connectivity for a connector by name using current or supplied settings.
func (r *Runtime) Test(ctx context.Context, name string, cfg Settings) TestResult {
	var err error
	switch name {
	case "datadog":
		err = testDatadog(ctx, cfg)
	case "kafka":
		err = testKafka(ctx, cfg)
	case "bigquery":
		err = testBigQuery(ctx, cfg)
	case "pubsub":
		err = testPubSub(ctx, cfg)
	case "newrelic":
		err = testNewRelic(ctx, cfg)
	default:
		err = fmt.Errorf("unknown connector %s", name)
	}
	if err != nil {
		return TestResult{OK: false, Error: err.Error()}
	}
	return TestResult{OK: true}
}

// SettingsFor returns the loaded settings for a connector name.
func (r *Runtime) SettingsFor(name string) (Settings, bool) {
	return r.settings(name)
}

// ApplySettings updates one connector in the in-memory runtime (after save).
func (r *Runtime) ApplySettings(cfg Settings) {
	r.mu.Lock()
	r.byName[cfg.Name] = cfg
	r.enabled[cfg.Name] = cfg.Enabled
	r.mu.Unlock()
	r.invalidateClients(cfg.Name)
}

// Remove clears one connector from the in-memory runtime (after delete).
func (r *Runtime) Remove(name string) {
	r.mu.Lock()
	delete(r.byName, name)
	delete(r.enabled, name)
	r.mu.Unlock()
	r.invalidateClients(name)
}
