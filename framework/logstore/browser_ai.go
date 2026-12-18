package logstore

import (
	"context"
	"crypto/rand"
	"database/sql"
	"database/sql/driver"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net"
	"net/url"
	"os"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode"

	"unicode/utf8"

	"github.com/gateway/gateway/framework/dbdialect"
	"github.com/gateway/gateway/framework/encrypt"
	"github.com/gateway/gateway/framework/envutil"
	"github.com/google/uuid"
	"golang.org/x/net/idna"
	"gorm.io/gorm"
)

var bpeTokenRegex = regexp.MustCompile(`(?i:'s|'t|'re|'ve|'m|'ll|'d)|[^\r\n\p{L}\p{N}]?\p{L}+|\p{N}{1,3}|[^\s\p{L}\p{N}]+|\s+`)

// dialName returns the canonical GORM dialector name (postgres/oracle/mysql/sqlserver/sqlite).
func dialName(db *gorm.DB) string {
	if db == nil || db.Dialector == nil {
		return ""
	}
	return dbdialect.NormalizeDialect(db.Dialector.Name())
}

// lowerCol is LOWER(col) that stays valid when col is CLOB on Oracle.
func lowerCol(db *gorm.DB, col string) string {
	return dbdialect.LowerColumn(dialName(db), col)
}

// CountAccurateTokens performs subword BPE token estimation matching modern LLM tokenizers (tiktoken/cl100k/o200k).
func CountAccurateTokens(text string) int {
	text = strings.TrimSpace(text)
	if text == "" {
		return 0
	}
	matches := bpeTokenRegex.FindAllString(text, -1)
	if len(matches) == 0 {
		return 1
	}
	total := 0
	for _, m := range matches {
		trimmed := strings.TrimSpace(m)
		runeCount := utf8.RuneCountInString(trimmed)
		if runeCount > 4 {
			total += (runeCount + 3) / 4
		} else {
			total++
		}
	}
	if total == 0 && len(text) > 0 {
		total = 1
	}
	return total
}

var pacHostSafe = regexp.MustCompile(`^[a-z0-9.-]+$`)
var pacProxyAddrSafe = regexp.MustCompile(`^[A-Za-z0-9.:\[\]-]+$`)
var nicGUID = regexp.MustCompile(`(?i)\{[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\}`)
var ideExeAtHash = regexp.MustCompile(`(?i)\b[\w.-]+\.exe\*@`)
var hexAtHash24 = regexp.MustCompile(`(?i)@[a-f0-9]{24,}`)
var cpuVendorTelemetry = regexp.MustCompile(`(?i)\b(?:amd|intel|qualcomm|apple)\b.+\b(?:cpu|gpu|mhz|ghz)\b`)

// IsOpaqueOrWirePrompt reports IDE/binary/wire junk that must never drive Guard Bot or Prompt Logs.
func IsOpaqueOrWirePrompt(s string) bool {
	return looksLikeBinaryOrWireGarbage(s)
}

// IsNonPromptWireRequest checks whether a prompt is an internal wire token, model selector name,
// upload URL/service pointer, or tool invocation command that must never be evaluated by Guard Rules
// or persisted in Prompt Logs.
func IsNonPromptWireRequest(s string) bool {
	t := strings.TrimSpace(s)
	if t == "" {
		return false
	}
	low := strings.ToLower(t)
	if strings.Contains(low, "/contrib_service") || strings.Contains(low, "contrib_service") || strings.HasPrefix(low, "/contrib/") {
		return true
	}
	if low == "@ upload_attachment" || low == "@upload_attachment" || low == "upload_attachment" || strings.HasPrefix(low, "@ upload_attachment") || strings.HasPrefix(low, "upload_attachment") {
		return true
	}
	if strings.HasPrefix(low, "gemini-1.") || strings.HasPrefix(low, "gemini-2.") || strings.HasPrefix(low, "gemini-pro") || strings.HasPrefix(low, "gemini-flash") || strings.HasPrefix(low, "gemini-ultra") || strings.HasPrefix(low, "gemini-nano") {
		return true
	}
	if strings.Contains(low, "openxmlformats") || strings.Contains(low, "wordprocessingml") || strings.Contains(low, "spreadsheetml") || strings.Contains(low, "presentationml") || strings.Contains(low, "2fvnd.") {
		return true
	}
	if strings.Contains(low, "ic3product") || strings.Contains(low, "copilotconsumer") || strings.Contains(low, "getuserproperties") || strings.Contains(low, "getmigrationstatus") || strings.Contains(low, "getispicassouser") || strings.Contains(low, "useglobalendpoint") {
		return true
	}
	// Background telemetry, web push capabilities, analytics, beacon payloads (ChatGPT, Claude, etc.)
	if strings.Contains(low, "app_name") || strings.Contains(low, "has_web_push") || strings.Contains(low, "web_push_") || strings.Contains(low, "is_dark_mode") || strings.Contains(low, "screen_height") || strings.Contains(low, "pixel_ratio") || strings.Contains(low, "notification_permission") {
		return true
	}
	if strings.Contains(low, "/uc/") || strings.Contains(low, "/lat/") || strings.Contains(low, "/telemetry") || strings.Contains(low, "/analytics") || strings.Contains(low, "/beacon") || strings.Contains(low, "/ces/") {
		return true
	}
	// Chrome / browser internal noise that must never become Prompt History
	if strings.Contains(low, "net::err_") || strings.Contains(low, "failure_data") || strings.Contains(low, "\"custom_error\"") {
		return true
	}
	if strings.Contains(low, "windows nt ") || strings.HasPrefix(low, "mozilla/5.0") || strings.Contains(low, "applewebkit/") {
		return true
	}
	if strings.HasPrefix(low, "{\"action\":") || strings.HasPrefix(low, "{\"action\" :") || strings.HasPrefix(low, "{\"action\": \"") {
		return true
	}
	if strings.HasPrefix(low, "{") && strings.HasSuffix(low, "}") && (strings.Contains(low, "\"action\":") || strings.Contains(low, "\"target\":") || strings.Contains(low, "\"method\":")) && !strings.Contains(low, "\"prompt\":") && !strings.Contains(low, "\"query\":") && !strings.Contains(low, "\"text\":") && !strings.Contains(low, "\"message\":") {
		return true
	}
	return false
}

// IsInternalHostOrDomain reports whether a host, domain, or raw URL represents an internal loopback,
// private network (RFC 1918), internal portal (SERVER_DOMAIN), or gateway infrastructure.
func normalizeInternalCheckHost(rawHost string) string {
	h := strings.ToLower(strings.TrimSpace(rawHost))
	if h == "" {
		return ""
	}
	if idx := strings.Index(h, "://"); idx != -1 {
		h = h[idx+3:]
	}
	if idx := strings.Index(h, "/"); idx != -1 {
		h = h[:idx]
	}
	if hostOnly, _, err := net.SplitHostPort(h); err == nil {
		h = hostOnly
	}
	return strings.Trim(h, "[]")
}

func hostFromEnvURL(key string) string {
	v := strings.ToLower(strings.TrimSpace(os.Getenv(key)))
	if v == "" {
		return ""
	}
	return normalizeInternalCheckHost(v)
}

// IsRakshaOwnHost: loopback or the Raksha server itself. Never a Target, even when listed.
func IsRakshaOwnHost(rawHost string) bool {
	h := normalizeInternalCheckHost(rawHost)
	if h == "" {
		return false
	}
	if h == "localhost" || h == "0.0.0.0" {
		return true
	}
	if ip := net.ParseIP(h); ip != nil && (ip.IsLoopback() || ip.IsUnspecified()) {
		return true
	}
	for _, key := range []string{"SERVER_DOMAIN", "GATEWAY_BACKEND_URL"} {
		if own := hostFromEnvURL(key); own != "" && (h == own || strings.HasSuffix(h, "."+own)) {
			return true
		}
	}
	return false
}

func IsInternalHostOrDomain(rawHost string) bool {
	h := normalizeInternalCheckHost(rawHost)
	if h == "" {
		return false
	}
	if IsRakshaOwnHost(h) {
		return true
	}
	if strings.HasSuffix(h, ".local") || strings.HasSuffix(h, ".internal") || strings.HasSuffix(h, ".lan") || strings.HasSuffix(h, ".home") || strings.HasSuffix(h, ".corp") {
		return true
	}
	if ip := net.ParseIP(h); ip != nil {
		if ip.IsPrivate() || ip.IsLinkLocalUnicast() {
			return true
		}
	}
	return false
}

// ShouldSkipInternalTraffic: internal portal / LAN traffic is not logged, unless the
// admin explicitly added that internal host as a Target Website (intranet AI).
// The Raksha server and loopback are always skipped.
func (m *BrowserAIManager) ShouldSkipInternalTraffic(ctx context.Context, hosts ...string) bool {
	internal := false
	for _, h := range hosts {
		if strings.TrimSpace(h) == "" {
			continue
		}
		if IsRakshaOwnHost(h) {
			return true
		}
		if IsInternalHostOrDomain(h) {
			internal = true
		}
	}
	if !internal {
		return false
	}
	targets, err := m.GetTargets(ctx)
	if err != nil {
		return true
	}
	for _, h := range hosts {
		nh := normalizeInternalCheckHost(h)
		if nh == "" {
			continue
		}
		for _, t := range targets {
			td := NormalizeDomain(t.Domain)
			if td != "" && (nh == td || strings.HasSuffix(nh, "."+td)) {
				return false
			}
		}
	}
	return true
}

func defaultProxyAddrFromEnv() string {
	// Only GATEWAY_PROXY_ADDR. PROXY_PORT is the docker gateway port (e.g. 18183),
	// not the laptop Guard MitM bind — using it advertised a dead proxy in PAC.
	if v := envutil.Get("PROXY_ADDR"); v != "" {
		return v
	}
	// No stale hardcoded port — set GATEWAY_PROXY_ADDR (or legacy GATEWAY_PROXY_ADDR) in .env.
	return ""
}

// looksLikeBinaryOrWireGarbage rejects IDE/proxy decode soup that is not a real typed prompt.
// Mirrors apps/browser-guard/proxy/browser_ai_proxy.py::_looks_like_binary_or_wire_garbage.
func looksLikeBinaryOrWireGarbage(s string) bool {
	t := strings.TrimSpace(s)
	if t == "" {
		return true
	}
	low := strings.ToLower(t)

	// Google WebChannel session heartbeat / transport pings (never typed prompts)
	if strings.HasPrefix(low, "count=") || strings.Contains(low, "&ofs=") || strings.Contains(low, "req0___data__") || strings.Contains(low, "processsession") {
		return true
	}

	// Cursor / IDE exe attestation + content hashes (not typed chat)
	if strings.Contains(low, "cursor.exe") || ideExeAtHash.MatchString(t) {
		return true
	}
	if strings.Contains(low, ".exe") && strings.Contains(t, "@") && hexAtHash24.MatchString(t) {
		return true
	}
	if strings.Contains(low, "intel(r)") || strings.Contains(low, "core(tm)") {
		return true
	}
	if strings.Contains(low, "cpu @") && strings.Contains(low, "ghz") {
		return true
	}
	if cpuVendorTelemetry.MatchString(t) && len([]rune(t)) < 120 {
		return true
	}
	if strings.Contains(t, "*") && strings.Contains(t, "@") && len([]rune(t)) >= 40 {
		hexish := 0
		runesT := []rune(t)
		for _, r := range runesT {
			if (r >= '0' && r <= '9') || (r >= 'a' && r <= 'f') || (r >= 'A' && r <= 'F') {
				hexish++
			}
		}
		if float64(hexish)/float64(len(runesT)) >= 0.5 {
			return true
		}
	}

	for _, r := range t {
		if r < 9 || (r > 10 && r < 32 && r != 13) || r == 127 {
			return true
		}
	}
	runes := []rune(t)
	n := len(runes)

	// Only reject true replacement-character mojibake (>= 8% of content).
	// NEVER treat non-ASCII (Tamil, Hindi, Arabic, Chinese, Russian, emojis, etc.) as garbage!
	mojibake := 0
	for _, r := range runes {
		if r == '\ufffd' {
			mojibake++
		}
	}
	if n > 0 && float64(mojibake)/float64(n) >= 0.08 {
		return true
	}

	// Any non-ASCII Unicode script (Tamil, Hindi, Chinese, Japanese, Arabic, Russian, emojis, etc.)
	// is ALWAYS a real user prompt in world languages. Never drop by language!
	for _, r := range runes {
		if r > 127 {
			return false
		}
	}

	alnum, other := 0, 0
	for _, r := range runes {
		switch {
		case (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') || (r >= '0' && r <= '9'):
			alnum++
		case r == ' ' || r == '\t' || r == '\n' || r == '\r':
			// whitespace
		default:
			other++
		}
	}

	// User-typed symbols of ANY length, emojis, or punctuation (e.g. "!@#$%^%%#$%@#!^", "@$$$%@#$%$%@$%", "$$$", "???")
	// must ALWAYS be preserved in Prompt Logs and evaluated by Guard Rules!
	if alnum == 0 && other > 0 {
		return false
	}

	return false
}

// GuardSeverityScore maps rule severity to predictive risk score + label.
func GuardSeverityScore(severity string) (int, string) {
	return guardSeverityScore(severity)
}

// guardSeverityScore maps rule severity to predictive risk score + label.
func guardSeverityScore(severity string) (int, string) {
	switch strings.ToUpper(strings.TrimSpace(severity)) {
	case "CRITICAL":
		return 95, "CRITICAL"
	case "HIGH":
		return 80, "HIGH"
	case "MEDIUM":
		return 55, "MEDIUM"
	case "LOW":
		return 30, "LOW"
	default:
		return 85, "HIGH"
	}
}

// CompileGuardRegex builds a case-insensitive RE2 pattern, stripping leading flags, PCRE lookaround syntax,
// and normalizing full-string anchors (^...$) into word boundaries for reliable DLP sentence inspection.
// collectGuardMatchWords returns unique substrings that matched re in text (for Prompt Log View).
func collectGuardMatchWords(re *regexp.Regexp, text string, limit int) []string {
	if re == nil || strings.TrimSpace(text) == "" {
		return nil
	}
	if limit <= 0 {
		limit = 12
	}
	out := make([]string, 0, limit)
	seen := map[string]struct{}{}
	for _, sp := range GuardMatchSpans(re, text, limit*4) {
		s := text[sp[0]:sp[1]]
		s = strings.Join(strings.Fields(s), " ")
		s = strings.TrimSpace(s)
		if s == "" {
			continue
		}
		if len(s) > 80 {
			s = s[:77] + "..."
		}
		key := strings.ToLower(s)
		if _, ok := seen[key]; ok {
			continue
		}
		seen[key] = struct{}{}
		out = append(out, s)
		if len(out) >= limit {
			break
		}
	}
	return out
}

// Word-edge emulation for RE2 (no lookarounds): one non-word char or the text edge.
// The admin's token sits in the gwcore group so masking/match words skip the edge char.
const (
	guardEdgeL    = `(?:^|[^0-9A-Za-z_])`
	guardEdgeR    = `(?:[^0-9A-Za-z_]|$)`
	guardCoreName = "gwcore"
)

var errGuardLookaround = errors.New("lookahead/lookbehind ((?=, (?!, (?<=, (?<!) is not supported in Guard Rule regex")

// guardAnchorPositions returns indexes of unescaped ^ / $ outside character classes.
func guardAnchorPositions(body string) []int {
	var pos []int
	inClass := false
	classOpenAt := -1
	for i := 0; i < len(body); i++ {
		c := body[i]
		if c == '\\' {
			i++
			continue
		}
		if inClass {
			if c == ']' && i != classOpenAt {
				inClass = false
			}
			continue
		}
		if c == '[' {
			inClass = true
			classOpenAt = i + 1
			if i+1 < len(body) && body[i+1] == '^' {
				classOpenAt = i + 2
			}
			continue
		}
		if c == '^' || c == '$' {
			pos = append(pos, i)
		}
	}
	return pos
}

// normalizeGuardAnchors mirrors the agent/proxy rule: ^X$ / ^X / X$ mean "X as its own
// token" inside a whole prompt, not "the entire prompt".
func normalizeGuardAnchors(body string) string {
	if len(body) < 2 {
		return body
	}
	pos := guardAnchorPositions(body)
	last := len(body) - 1
	starts, ends := false, false
	for _, x := range pos {
		if x == 0 {
			starts = true
		}
		if x == last {
			ends = true
		}
	}
	if !starts && !ends {
		return body
	}
	for _, x := range pos {
		if !(starts && x == 0) && !(ends && x == last) {
			return body // anchored alternation etc. — keep as written
		}
	}
	lo, hi := 0, len(body)
	if starts {
		lo = 1
	}
	if ends {
		hi = last
	}
	core := body[lo:hi]
	if core == "" {
		return body
	}
	out := ""
	if starts {
		out += guardEdgeL
	}
	out += "(?P<" + guardCoreName + ">" + core + ")"
	if ends {
		out += guardEdgeR
	}
	return out
}

func hasGuardLookaround(p string) bool {
	for _, tok := range []string{"(?=", "(?!", "(?<=", "(?<!"} {
		if strings.Contains(p, tok) {
			return true
		}
	}
	return false
}

func CompileGuardRegex(pattern string) (*regexp.Regexp, error) {
	p := strings.TrimSpace(pattern)
	if len(p) >= 4 && strings.EqualFold(p[:4], "(?i)") {
		p = p[4:]
	} else if len(p) >= 5 && strings.EqualFold(p[:5], "(?-i)") {
		p = p[5:]
	}
	if hasGuardLookaround(p) {
		return nil, errGuardLookaround
	}
	return regexp.Compile("(?i)" + normalizeGuardAnchors(p))
}

// GuardMatchSpans returns [start, end) of each match, narrowed to the admin's token
// (gwcore) when the pattern was anchor-normalized.
func GuardMatchSpans(re *regexp.Regexp, text string, n int) [][2]int {
	if re == nil || text == "" {
		return nil
	}
	core := re.SubexpIndex(guardCoreName)
	var out [][2]int
	for _, m := range re.FindAllStringSubmatchIndex(text, n) {
		if core > 0 && 2*core+1 < len(m) && m[2*core] >= 0 {
			out = append(out, [2]int{m[2*core], m[2*core+1]})
		} else {
			out = append(out, [2]int{m[0], m[1]})
		}
	}
	return out
}

// MaskGuardMatches masks every match of a Guard Rule (token only, never the edge char).
func MaskGuardMatches(re *regexp.Regexp, text string, mask func(string) string) string {
	spans := GuardMatchSpans(re, text, -1)
	if len(spans) == 0 {
		return text
	}
	var b strings.Builder
	prev := 0
	for _, sp := range spans {
		b.WriteString(text[prev:sp[0]])
		b.WriteString(mask(text[sp[0]:sp[1]]))
		prev = sp[1]
	}
	b.WriteString(text[prev:])
	return b.String()
}

type BrowserAILog struct {
	ID        string    `gorm:"primaryKey;type:varchar(128)" json:"id"`
	Timestamp time.Time `gorm:"index" json:"timestamp"`
	Platform  string    `gorm:"type:varchar(128);index" json:"platform"`
	// Domain: monitored target host (indexed) — also kept in Metadata for legacy readers.
	Domain            string  `gorm:"type:varchar(255);index" json:"domain"`
	UserPromptPreview string  `json:"user_prompt_preview"`
	UserPromptFull    string  `gorm:"type:text" json:"user_prompt_full"`
	EstTokens         int     `json:"est_tokens"`
	PromptTokens      int     `json:"prompt_tokens"`
	CompletionTokens  int     `json:"completion_tokens"`
	TotalTokens       int     `json:"total_tokens"`
	AudioDurationSec  float64 `json:"audio_duration_sec"`
	Cost              float64 `json:"cost"`
	ClientIP          string  `json:"client_ip"`
	AgentID           string  `gorm:"type:varchar(191);index" json:"agent_id"`
	AgentHostname     string  `json:"agent_hostname"`
	Status            string  `gorm:"type:varchar(64);index" json:"status"`
	Action            string  `json:"action"`
	RuleTriggered     string  `json:"rule_triggered"`
	RiskScore         int     `json:"risk_score"`
	PredictiveRisk    string  `json:"predictive_risk"`    // "LOW", "MEDIUM", "HIGH", "CRITICAL"
	PredictedCategory string  `json:"predicted_category"` // "SAFE", "CONFIDENTIAL_DATA_REDACTED", "SECURITY_POLICY_VIOLATION", "SUSPICIOUS_CONTENT", "FILE_VERIFICATION_FAILED", "UNSCANNED_FILE", …
	ReplyBotProvider  string  `json:"reply_bot_provider"`
	ReplyBotModel     string  `json:"reply_bot_model"`
	ReplyBotText      string  `gorm:"type:text" json:"reply_bot_text"`
	// Attachment* — intercepted file upload stored under APP_DIR/attachments (legacy: pdf/).
	AttachmentName        string     `json:"attachment_name,omitempty"`
	AttachmentStoredName  string     `json:"attachment_stored_name,omitempty"` // basename only under pdf/
	AttachmentContentType string     `json:"attachment_content_type,omitempty"`
	AttachmentSizeBytes   int64      `json:"attachment_size_bytes,omitempty"`
	AttachmentPath        string     `json:"attachment_path,omitempty"` // relative path under APP_DIR
	AttachmentExpiresAt   *time.Time `json:"attachment_expires_at,omitempty"`
	// Active Directory Domain & Corporate User Identity
	ADDomain   string    `gorm:"type:varchar(255);index" json:"ad_domain"`
	ADUpn      string    `gorm:"type:varchar(255);index" json:"ad_upn"`
	DomainUser string    `json:"domain_user"`
	Metadata   string    `gorm:"type:text" json:"metadata"`
	CreatedAt  time.Time `json:"created_at"`
	// UserEmail: read-only, filled from the Guard agent (contact email → AD UPN → username) when listing.
	UserEmail string `gorm:"-" json:"user_email"`
	// AgentUser: read-only laptop user name from the Guard agent (DOMAIN\user, user, or AD UPN).
	AgentUser string `gorm:"-" json:"agent_user"`
}

// BrowserAISearchLog represents an enterprise search event stored in Postgres (visible in pgAdmin).
type BrowserAISearchLog struct {
	ID             string    `gorm:"primaryKey;type:varchar(128)" json:"id"`
	Timestamp      time.Time `gorm:"index" json:"timestamp"`
	Engine         string    `gorm:"type:varchar(64);index" json:"engine"`   // "Google", "Bing", "Safari / Apple", "DuckDuckGo", "Yahoo"
	Browser        string    `gorm:"type:varchar(64);index" json:"browser"`  // "Edge", "Chrome", "Safari", "Firefox", "Brave"
	IsIncognito    bool      `gorm:"index" json:"is_incognito"`              // true if incognito / private mode
	Query          string    `gorm:"type:text" json:"query"`                 // Searched keywords
	ClickedURL     string    `gorm:"type:text" json:"clicked_url"`           // URL of search result link clicked
	ClickedTitle   string    `gorm:"type:text" json:"clicked_title"`
	URL            string    `gorm:"type:text" json:"url"`                   // Raw search URL
	Host           string    `gorm:"type:varchar(255);index" json:"host"`    // Search engine host
	ClientIP       string    `json:"client_ip"`
	AgentHostname  string    `json:"agent_hostname"`
	AgentID        string    `gorm:"type:varchar(191);index" json:"agent_id"`
	RiskScore      int       `json:"risk_score"`
	PredictiveRisk string    `gorm:"type:varchar(32);index" json:"predictive_risk"` // "LOW" | "MEDIUM" | "HIGH" | "CRITICAL"
	RiskCategory   string    `json:"risk_category"`
	CreatedAt      time.Time `json:"created_at"`
	// UserEmail: read-only, filled from the Guard agent (contact email → AD UPN → username) when listing.
	UserEmail string `gorm:"-" json:"user_email"`
	// AgentUser: read-only laptop user name from the Guard agent (DOMAIN\user, user, or AD UPN).
	AgentUser string `gorm:"-" json:"agent_user"`
}

func (BrowserAISearchLog) TableName() string { return "browser_ai_search_logs" }

// BrowserGuardFleetConfigID is the singleton fleet defaults row.
const BrowserGuardFleetConfigID = "browser-guard-fleet-default"

// BrowserGuardFleetConfig stores company-wide Guard defaults in the same Postgres DB
// (laptop + network modes). Agents pull this on heartbeat; local JSON is install override only.
type BrowserGuardFleetConfig struct {
	ID               string    `gorm:"primaryKey;type:varchar(128)" json:"id"`
	DefaultProxyAddr string    `json:"default_proxy_addr"`
	PacAdvertiseAddr string    `json:"pac_advertise_addr"`
	ServerModePolicy string    `json:"server_mode_policy"` // endpoint_default | network_allowed | network_preferred
	ListenHostPolicy string    `json:"listen_host_policy"` // 127.0.0.1 | 0.0.0.0
	PacSyncSeconds   int       `json:"pac_sync_seconds"`
	AgentTypeDefault string    `json:"agent_type_default"` // endpoint | network
	BackendURLHint   string    `json:"backend_url_hint"`
	Notes            string    `gorm:"type:text" json:"notes"`
	UpdatedAt        time.Time `json:"updated_at"`
	UpdatedBy        string    `json:"updated_by"`
}

func (BrowserGuardFleetConfig) TableName() string { return "browser_guard_fleet_config" }

// BrowserGuardRebuildLog is one row per admin "Rebuild" press (success or failure).
type BrowserGuardRebuildLog struct {
	ID            string    `gorm:"primaryKey;type:varchar(128)" json:"id"`
	Status        string    `gorm:"type:varchar(32);index" json:"status"` // success | failed
	Mode          string    `json:"mode"`                // prebuilt (code hot-update only) | rebuilt (installers rebuilt)
	Version       string    `json:"version"`
	MacVersion    string    `json:"mac_version"`
	WindowsReady  bool      `json:"windows_ready"`
	MacosReady    bool      `json:"macos_ready"`
	BundleSHA     string    `gorm:"type:varchar(64)" json:"bundle_sha"`
	BundleFiles   int       `json:"bundle_files"`
	GuardVersions string    `json:"guard_versions"`
	Message       string    `gorm:"type:text" json:"message"`
	Log           string    `gorm:"type:text" json:"log"`
	RequestedBy   string    `json:"requested_by"`
	DurationMs    int64     `json:"duration_ms"`
	CreatedAt     time.Time `gorm:"index" json:"created_at"`
}

func (BrowserGuardRebuildLog) TableName() string { return "browser_guard_rebuild_logs" }

// RecordGuardRebuild stores a Rebuild history row.
func (m *BrowserAIManager) RecordGuardRebuild(ctx context.Context, entry *BrowserGuardRebuildLog) error {
	db := m.GetDB()
	if db == nil || entry == nil {
		return fmt.Errorf("database not initialized")
	}
	if entry.ID == "" {
		entry.ID = uuid.New().String()
	}
	if entry.CreatedAt.IsZero() {
		entry.CreatedAt = time.Now()
	}
	return db.WithContext(ctx).Create(entry).Error
}

// ListGuardRebuilds returns the newest Rebuild history rows first.
func (m *BrowserAIManager) ListGuardRebuilds(ctx context.Context, limit int) ([]BrowserGuardRebuildLog, error) {
	db := m.GetDB()
	out := []BrowserGuardRebuildLog{}
	if db == nil {
		return out, nil
	}
	if limit <= 0 || limit > 500 {
		limit = 50
	}
	err := db.WithContext(ctx).Order("created_at DESC").Limit(limit).Find(&out).Error
	return out, err
}

// BrowserAIAgent tracks every installed Guard EXE (unlimited scale in gateway_new).
type BrowserAIAgent struct {
	ID       string `gorm:"primaryKey;type:varchar(191)" json:"id"`
	Hostname string `gorm:"type:varchar(255);index" json:"hostname"`
	Username string `json:"username"`
	// ContactEmail: preferred address for Guard Insights warning mail (optional).
	ContactEmail string `json:"contact_email"`
	// ContactEmailPinned: admin saved (or cleared) ContactEmail — heartbeats and warning mails never change it.
	ContactEmailPinned bool   `gorm:"default:false" json:"contact_email_pinned"`
	IPAddress          string `json:"ip_address"`
	MacAddress         string `json:"mac_address"`
	TransportName      string `json:"transport_name"`
	OSVersion          string `json:"os_version"`
	AgentVersion       string `json:"agent_version"`
	// AgentType: endpoint (laptop Guard) | network (shared/server proxy). Same dashboard.
	AgentType string `gorm:"type:varchar(32);index" json:"agent_type"`
	// HealthStatus: ok | degraded | error — reported by Guard EXE health loop.
	HealthStatus       string `json:"health_status"`
	HealthDetail       string `gorm:"type:text" json:"health_detail"`
	Status             string `gorm:"type:varchar(64);index" json:"status"` // active | uninstall_pending | uninstalled
	UninstallRequested bool   `json:"uninstall_requested"`
	// ExtensionStatus: connected | off | installed | not_installed | uninstalled
	ExtensionStatus          string     `gorm:"type:varchar(32);default:'not_installed'" json:"extension_status"`
	ExtensionLastSeenAt      *time.Time `json:"extension_last_seen_at,omitempty"`
	ExtensionStatusStartedAt *time.Time `json:"extension_status_started_at,omitempty"`
	// ExtensionInstances: every extension copy on this laptop (each Chrome/Edge/Brave
	// profile, Safari, Firefox) with its OWN status — one copy On no longer hides
	// another copy that the employee switched Off or removed.
	ExtensionInstances AgentExtensionInstances `gorm:"type:text" json:"extension_instances"`
	// SeenAIEmails: AI-site login addresses scraped by the extension / desktop Guard
	// (Agents → Email → Secondary). Separate from ContactEmail / AD UPN.
	SeenAIEmails AgentSeenAIEmails `gorm:"type:text" json:"seen_ai_emails"`
	// Per-Guard uninstall key (auto-generated). Hash for verify; Enc for admin reveal.
	UninstallKeyHash      string     `gorm:"type:varchar(128)" json:"-"`
	UninstallKeyEnc       string     `gorm:"type:text" json:"-"`
	HasUninstallKey       bool       `gorm:"-" json:"has_uninstall_key"`
	IsOnline              bool       `gorm:"-" json:"is_online"`
	UninstallKeyRotatedAt *time.Time `gorm:"index" json:"uninstall_key_rotated_at,omitempty"`
	LastSeenAt            time.Time  `gorm:"index" json:"last_seen_at"`
	InstalledAt           time.Time  `json:"installed_at"`
	// VersionUpdatedAt: first heartbeat on the current AgentVersion (install or auto-update).
	VersionUpdatedAt *time.Time `json:"version_updated_at,omitempty"`
	// ProxyBundleSHA: server-published proxy code the Guard is running ("" = code built into the installer).
	ProxyBundleSHA       string     `gorm:"type:varchar(64)" json:"proxy_bundle_sha"`
	ProxyBundleUpdatedAt *time.Time `json:"proxy_bundle_updated_at,omitempty"`
	UninstalledAt        *time.Time `json:"uninstalled_at,omitempty"`
	// Active Directory Domain & Identity (Enterprise AD / Entra ID)
	ADDomain       string    `gorm:"type:varchar(255);index" json:"ad_domain"`
	ADUpn          string    `gorm:"type:varchar(255);index" json:"ad_upn"`
	ADGroups       string    `gorm:"type:text" json:"ad_groups"`
	DomainUser     string    `json:"domain_user"`
	IsDomainJoined bool      `gorm:"default:false" json:"is_domain_joined"`
	CreatedAt      time.Time `json:"created_at"`
	UpdatedAt      time.Time `json:"updated_at"`
}

// AgentExtensionInstance is one browser-extension copy reported by the Guard.
type AgentExtensionInstance struct {
	ID          string `json:"id"`
	Browser     string `json:"browser"`
	ExtensionID string `json:"extension_id,omitempty"`
	Version     string `json:"version,omitempty"`
	// Status: connected | off | uninstalled
	Status string `json:"status"`
	// Unix seconds: last keepalive from this copy / when Status began.
	LastSeen    int64 `json:"last_seen,omitempty"`
	StatusSince int64 `json:"status_since,omitempty"`
	// BrowserOpen: false when that browser is fully quit (status is the last known one).
	BrowserOpen bool `json:"browser_open"`
}

// AgentExtensionInstances is stored as JSON text on browser_ai_agents.
type AgentExtensionInstances []AgentExtensionInstance

func (a AgentExtensionInstances) Value() (driver.Value, error) {
	if a == nil {
		return "[]", nil
	}
	b, err := json.Marshal(a)
	if err != nil {
		return nil, err
	}
	return string(b), nil
}

func (a *AgentExtensionInstances) Scan(value any) error {
	var raw []byte
	switch v := value.(type) {
	case nil:
		*a = nil
		return nil
	case string:
		raw = []byte(v)
	case []byte:
		raw = v
	default:
		return fmt.Errorf("unsupported extension_instances type %T", value)
	}
	if len(raw) == 0 {
		*a = nil
		return nil
	}
	var out AgentExtensionInstances
	if err := json.Unmarshal(raw, &out); err != nil {
		*a = nil
		return nil // never fail an agent row on a bad blob
	}
	*a = out
	return nil
}

// AgentSeenAIEmail is one AI-site login address observed on this Guard.
type AgentSeenAIEmail struct {
	Email      string `json:"email"`
	Platform   string `json:"platform,omitempty"`
	LastSeenAt string `json:"last_seen_at,omitempty"`
}

// AgentSeenAIEmails is stored as JSON text on browser_ai_agents.
type AgentSeenAIEmails []AgentSeenAIEmail

func (a AgentSeenAIEmails) Value() (driver.Value, error) {
	if a == nil {
		return "[]", nil
	}
	b, err := json.Marshal(a)
	if err != nil {
		return nil, err
	}
	return string(b), nil
}

func (a *AgentSeenAIEmails) Scan(value any) error {
	var raw []byte
	switch v := value.(type) {
	case nil:
		*a = nil
		return nil
	case string:
		raw = []byte(v)
	case []byte:
		raw = v
	default:
		return fmt.Errorf("unsupported seen_ai_emails type %T", value)
	}
	if len(raw) == 0 {
		*a = nil
		return nil
	}
	var out AgentSeenAIEmails
	if err := json.Unmarshal(raw, &out); err != nil {
		*a = nil
		return nil
	}
	*a = out
	return nil
}

func mergeAgentSeenAIEmails(existing, incoming AgentSeenAIEmails) AgentSeenAIEmails {
	by := map[string]AgentSeenAIEmail{}
	parseWhen := func(s string) time.Time {
		s = strings.TrimSpace(s)
		if s == "" {
			return time.Time{}
		}
		if t, err := time.Parse(time.RFC3339, s); err == nil {
			return t
		}
		if t, err := time.Parse(time.RFC3339Nano, s); err == nil {
			return t
		}
		return time.Time{}
	}
	put := func(item AgentSeenAIEmail) {
		em := normalizeSeenEmail(item.Email)
		if !looksLikeEmailAddr(em) {
			return
		}
		item.Email = em
		cur, ok := by[em]
		if !ok {
			by[em] = item
			return
		}
		if item.Platform != "" && cur.Platform == "" {
			cur.Platform = item.Platform
		}
		if parseWhen(item.LastSeenAt).After(parseWhen(cur.LastSeenAt)) {
			cur.LastSeenAt = item.LastSeenAt
			if item.Platform != "" {
				cur.Platform = item.Platform
			}
		}
		by[em] = cur
	}
	for _, it := range existing {
		put(it)
	}
	for _, it := range incoming {
		put(it)
	}
	out := make(AgentSeenAIEmails, 0, len(by))
	for _, it := range by {
		out = append(out, it)
	}
	sort.Slice(out, func(i, j int) bool {
		ti, tj := parseWhen(out[i].LastSeenAt), parseWhen(out[j].LastSeenAt)
		if !ti.Equal(tj) {
			return ti.After(tj)
		}
		return out[i].Email < out[j].Email
	})
	if len(out) > 64 {
		out = out[:64]
	}
	return out
}

const (
	promptDedupCrossWriterWindow = 10 * time.Second
	// Same writer packet retry. A real second Send of the same text after this
	// gap is a new Prompt Log row, even when the employee presses Send again quickly.
	promptDedupSameWriterWindow = 500 * time.Millisecond
	// How long the Guard may keep re-posting one file row after the server did not answer.
	fileRowRepostWindow = 24 * time.Hour
)

var fileRowIDPattern = regexp.MustCompile(`^[a-f0-9]{16,64}$`)

// fileRowIDFromMetadata returns the Guard's ID for one uploaded file of one Send ("" if absent).
func fileRowIDFromMetadata(metadata map[string]any) string {
	id, _ := metadata["file_row_id"].(string)
	if !fileRowIDPattern.MatchString(id) {
		return ""
	}
	return id
}

// differentFileRows is true when a recent row with the same file name is certainly another file:
// the same writer gave it another row ID, or another position/caption in the Send.
func differentFileRows(existing *BrowserAILog, prompt, rowID, writer string) bool {
	if !promptLogWritersFromJSON(existing.Metadata)[writer] {
		return false // the other writer's view of this file
	}
	var meta map[string]any
	_ = json.Unmarshal([]byte(existing.Metadata), &meta)
	if prevID := fileRowIDFromMetadata(meta); prevID != "" && rowID != "" {
		return prevID != rowID
	}
	prev := strings.ToLower(strings.TrimSpace(existing.UserPromptFull))
	cur := strings.ToLower(strings.TrimSpace(prompt))
	// "a.pdf" then "note (a.pdf)": the caption arrived a moment later for the same file.
	return !strings.Contains(prev, cur) && !strings.Contains(cur, prev)
}

// promptLogWriter: "extension" (browser extension check) or "proxy" (MitM / desktop).
func promptLogSendID(metadata map[string]any) string {
	if metadata == nil {
		return ""
	}
	for _, key := range []string{"eval_id", "send_id"} {
		if s, ok := metadata[key].(string); ok {
			if s = strings.TrimSpace(s); s != "" {
				return s
			}
		}
	}
	return ""
}

func promptLogSendIDFromJSON(raw string) string {
	if strings.TrimSpace(raw) == "" {
		return ""
	}
	var meta map[string]any
	if err := json.Unmarshal([]byte(raw), &meta); err != nil {
		return ""
	}
	return promptLogSendID(meta)
}

func promptLogWriter(metadata map[string]any) string {
	if metadata != nil {
		if src, ok := metadata["source"].(string); ok && strings.EqualFold(strings.TrimSpace(src), "extension") {
			return "extension"
		}
	}
	return "proxy"
}

// promptLogWritersFromJSON: writers that already reported this row.
func promptLogWritersFromJSON(raw string) map[string]bool {
	out := map[string]bool{}
	var meta map[string]any
	if strings.TrimSpace(raw) != "" && json.Unmarshal([]byte(raw), &meta) == nil {
		if ws, ok := meta["dedup_writers"].(string); ok && strings.TrimSpace(ws) != "" {
			for _, w := range strings.Split(ws, ",") {
				if w = strings.TrimSpace(w); w != "" {
					out[w] = true
				}
			}
			return out
		}
		out[promptLogWriter(meta)] = true
		return out
	}
	out["proxy"] = true
	return out
}

// promptLogAddWriter returns base metadata JSON with dedup_writers = previous ∪ writer.
func promptLogAddWriter(base, previous, writer string) string {
	writers := promptLogWritersFromJSON(previous)
	writers[writer] = true
	meta := map[string]any{}
	if strings.TrimSpace(base) != "" {
		if err := json.Unmarshal([]byte(base), &meta); err != nil {
			return ""
		}
	}
	list := make([]string, 0, len(writers))
	for w := range writers {
		list = append(list, w)
	}
	sort.Strings(list)
	meta["dedup_writers"] = strings.Join(list, ",")
	b, err := json.Marshal(meta)
	if err != nil {
		return ""
	}
	return SanitizeDBString(string(b))
}

func promptLogWriterFromJSON(raw string) string {
	if strings.TrimSpace(raw) == "" {
		return "proxy"
	}
	var meta map[string]any
	if err := json.Unmarshal([]byte(raw), &meta); err != nil {
		return "proxy"
	}
	return promptLogWriter(meta)
}

// promptLogAge tolerates rows stored as local time but read back as UTC (or the
// reverse) — the dedup query already matches both cutoffs for the same reason.
func promptLogAge(created time.Time) time.Duration {
	abs := func(d time.Duration) time.Duration {
		if d < 0 {
			return -d
		}
		return d
	}
	age := abs(time.Since(created))
	_, offSec := time.Now().Zone()
	if offSec != 0 {
		off := time.Duration(offSec) * time.Second
		if alt := abs(age - off); alt < age {
			age = alt
		}
		if alt := abs(age + off); alt < age {
			age = alt
		}
	}
	return age
}

// BrowserAIAgentExtensionStatusEvent records one continuous, server-observed
// browser extension state for an agent. The open row is the latest known state.
type BrowserAIAgentExtensionStatusEvent struct {
	ID        string     `gorm:"primaryKey;type:varchar(128)" json:"id"`
	AgentID   string     `gorm:"type:varchar(191);index;not null" json:"agent_id"`
	Status    string     `gorm:"type:varchar(32);index;not null" json:"status"`
	StartedAt time.Time  `gorm:"index;not null" json:"started_at"`
	EndedAt   *time.Time `gorm:"index" json:"ended_at,omitempty"`
	CreatedAt time.Time  `json:"created_at"`
}

// BrowserAIWarningEmailLog audits Guard Insights / Agents security warning emails.
type BrowserAIWarningEmailLog struct {
	ID            string    `gorm:"primaryKey;type:varchar(128)" json:"id"`
	SentAt        time.Time `gorm:"index" json:"sent_at"`
	ToEmail       string    `gorm:"type:varchar(255);index" json:"to_email"`
	Subject       string    `json:"subject"`
	Message       string    `gorm:"type:text" json:"message"`
	AgentID       string    `gorm:"type:varchar(191);index" json:"agent_id"`
	AgentHostname string    `json:"agent_hostname"`
	SentBy        string    `json:"sent_by"`
	Status        string    `json:"status"` // sent | failed
	ErrorDetail   string    `gorm:"type:text" json:"error_detail,omitempty"`
	CreatedAt     time.Time `json:"created_at"`
}

func (BrowserAIWarningEmailLog) TableName() string { return "browser_ai_warning_emails" }

// BrowserAIAgentInsightStats is per-agent action totals for Guard Insights (full DB, not windowed).
type BrowserAIAgentInsightStats struct {
	AgentID      string `json:"agent_id"`
	AllowedCount int64  `json:"allowed_count"`
	BlockedCount int64  `json:"blocked_count"`
	WarnCount    int64  `json:"warn_count"`
	RedactCount  int64  `json:"redact_count"`
	OtherCount   int64  `json:"other_count"`
	TotalCount   int64  `json:"total_count"`
}

// NormalizeBrowserAIAgentType maps free-form values onto endpoint|network.
func NormalizeBrowserAIAgentType(raw string) string {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "network", "server", "gateway", "corp", "shared":
		return "network"
	default:
		return "endpoint"
	}
}

// BrowserAIAgentSettings stores company uninstall-key policy (single row).
type BrowserAIAgentSettings struct {
	ID                  string    `gorm:"primaryKey;type:varchar(128)" json:"id"`
	UninstallKeyHash    string    `json:"-"`
	UninstallKeyEnc     string    `gorm:"type:text" json:"-"`
	RequireUninstallKey bool      `json:"require_uninstall_key"`
	KeyConfigured       bool      `gorm:"-" json:"key_configured"`
	UpdatedAt           time.Time `json:"updated_at"`
	UpdatedBy           string    `json:"updated_by"`
}

const BrowserAIAgentSettingsID = "browser-agent-settings-default"
const AgentHeartbeatLiveWindow = 5 * time.Minute // 300 seconds (resilient to network/sleep drops)
const AgentStatusActive = "active"
const AgentStatusPaused = "paused"
const AgentStatusInactive = "inactive"
const AgentStatusSleep = "sleep"
const AgentStatusShutdown = "shutdown"
const AgentStatusUninstalled = "uninstalled"
const AgentStatusUninstallPending = "uninstall_pending"

var (
	localHostIdentityOnce sync.Once
	localHostNameCached   string
	localHostIPsCached    map[string]struct{}
	missingGuardMarkMu    sync.Mutex
	missingGuardMarkLast  = map[string]time.Time{}
)

// localGuardProbeAddrsFromEnv builds Guard local probe targets from env (no hardcoded ports/hosts).
// Uses GATEWAY_GUARD_LOCAL_BASE and/or PAC_HTTP_PORT; optional GATEWAY_GUARD_PROBE_ADDRS (comma list host:port).
func localGuardProbeAddrsFromEnv() []string {
	if raw := strings.TrimSpace(envutil.Get("GATEWAY_GUARD_PROBE_ADDRS")); raw != "" {
		parts := strings.FieldsFunc(raw, func(r rune) bool {
			return r == ',' || r == ';' || r == ' ' || r == '\t' || r == '\n'
		})
		out := make([]string, 0, len(parts))
		for _, p := range parts {
			p = strings.TrimSpace(p)
			if p != "" {
				out = append(out, p)
			}
		}
		if len(out) > 0 {
			return out
		}
	}
	seen := map[string]struct{}{}
	var out []string
	add := func(addr string) {
		addr = strings.TrimSpace(addr)
		if addr == "" {
			return
		}
		if _, ok := seen[addr]; ok {
			return
		}
		seen[addr] = struct{}{}
		out = append(out, addr)
	}
	if base := strings.TrimSpace(envutil.Get("GATEWAY_GUARD_LOCAL_BASE")); base != "" {
		if u, err := url.Parse(base); err == nil && u.Host != "" {
			add(u.Host)
		}
	}
	port := strings.TrimSpace(envutil.Get("PAC_HTTP_PORT"))
	if port == "" {
		port = strings.TrimSpace(os.Getenv("PAC_HTTP_PORT"))
	}
	host := strings.TrimSpace(envutil.Get("PAC_HTTP_HOST"))
	if host == "" {
		host = strings.TrimSpace(os.Getenv("PAC_HTTP_HOST"))
	}
	if host != "" && port != "" {
		add(net.JoinHostPort(host, port))
	}
	// Optional Docker→host Guard probe host (set explicitly; never assumed in code).
	if dockerHost := strings.TrimSpace(envutil.Get("GATEWAY_GUARD_DOCKER_HOST")); dockerHost != "" && port != "" {
		add(net.JoinHostPort(dockerHost, port))
	} else if dockerHost := strings.TrimSpace(os.Getenv("GATEWAY_GUARD_DOCKER_HOST")); dockerHost != "" && port != "" {
		add(net.JoinHostPort(dockerHost, port))
	}
	return out
}

// hostReachabilityPortsFromEnv: optional GATEWAY_AGENT_REACHABILITY_PORTS (comma-separated).
// Empty → skip remote LAN reachability probes (local Guard probe via env still applies).
func hostReachabilityPortsFromEnv() []string {
	raw := strings.TrimSpace(envutil.Get("GATEWAY_AGENT_REACHABILITY_PORTS"))
	if raw == "" {
		raw = strings.TrimSpace(os.Getenv("GATEWAY_AGENT_REACHABILITY_PORTS"))
	}
	if raw == "" {
		return nil
	}
	parts := strings.FieldsFunc(raw, func(r rune) bool {
		return r == ',' || r == ';' || r == ' ' || r == '\t' || r == '\n'
	})
	out := make([]string, 0, len(parts))
	for _, p := range parts {
		p = strings.TrimSpace(p)
		if p == "" {
			continue
		}
		// Accept "445" or ":445"
		p = strings.TrimPrefix(p, ":")
		if _, err := strconv.Atoi(p); err != nil {
			continue
		}
		out = append(out, p)
	}
	return out
}

type BrowserGuardRule struct {
	ID                    string `gorm:"primaryKey;type:varchar(128)" json:"id"`
	Name                  string `json:"name"`
	RuleType              string `json:"rule_type"`                                      // "regex" (default) or "ai_bot"
	BotProvider           string `json:"bot_provider"`                                   // e.g. "openai", "anthropic", "gemini"
	BotModel              string `json:"bot_model"`                                      // e.g. "gpt-4o-mini", "claude-3-5-haiku"
	BotPrompt             string `gorm:"type:text" json:"bot_prompt"`                    // Custom evaluation instruction for the LLM
	BotReferenceImage     string `gorm:"type:text" json:"bot_reference_image,omitempty"` // Base64 reference template (vision rules)
	BotReferenceImageType string `json:"bot_reference_image_type,omitempty"`             // e.g. image/png
	Severity              string `json:"severity"`                                       // "CRITICAL", "HIGH", "MEDIUM"
	Action                string `json:"action"`                                         // "BLOCK", "REDACT", or "WARN"
	Pattern               string `json:"pattern"`
	Active                bool   `json:"active"`
	Description           string `json:"description"`
	WarningMessage        string `json:"warning_message"` // shown in-chat when this rule blocks
	// ScopeType/ScopeID: common = everyone; customer|business_unit|team|user = assigned only.
	ScopeType  string    `gorm:"type:varchar(32);index;default:common" json:"scope_type"`
	ScopeID    string    `gorm:"type:varchar(191);index" json:"scope_id"`
	ScopeLabel string    `json:"scope_label"`
	CreatedAt  time.Time `json:"created_at"`
}

// BrowserControlSettings is a single-row policy for browser AI interaction controls.
type BrowserControlSettings struct {
	ID            string `gorm:"primaryKey;type:varchar(191)" json:"id"`
	Enabled       bool   `gorm:"default:true" json:"enabled"`     // master switch for upload control
	BlockUpload   bool   `json:"block_upload"`                    // block file uploads to AI sites
	UploadWarning string `gorm:"type:text" json:"upload_warning"` // shown when this upload policy blocks; empty = no message
	// ScopeType/ScopeID: common default row id=browser-controls-default; others are per-assignment copies.
	ScopeType  string `gorm:"type:varchar(32);index;default:common" json:"scope_type"`
	ScopeID    string `gorm:"type:varchar(191);index" json:"scope_id"`
	ScopeLabel string `json:"scope_label"`
	// OverriddenFields: comma-separated JSON field names this scoped row explicitly
	// overrides. Every other field is inherited live from Common (and from broader
	// scopes for agents: Customer → BU → Team → User). Always empty on Common.
	OverriddenFields string `gorm:"type:text" json:"overridden_fields"`
	// AttachmentRetention: temporary file binary storage retention ("10m" | "1h" | "2h" | "1d" | "7d")
	AttachmentRetention string `json:"attachment_retention"`
	// Search log retention: when SearchLogAutoDelete is true, logs older than
	// SearchLogRetention (1d|7d|30d|90d|180d|365d) are purged automatically.
	SearchLogAutoDelete bool   `json:"search_log_auto_delete"`
	SearchLogRetention  string `json:"search_log_retention"` // "1d" | "7d" | "30d" | "90d" | "180d" | "365d"
	// Prompt log retention: when PromptLogAutoDelete is true, logs older than
	// PromptLogRetention (1d|7d|30d|90d|180d|365d) are purged automatically.
	PromptLogAutoDelete bool   `json:"prompt_log_auto_delete"`
	PromptLogRetention  string `json:"prompt_log_retention"` // "1d" | "7d" | "30d" | "90d" | "180d" | "365d"

	// Corporate Domain & Workspace Enforcement
	EnforceCorporateDomains bool   `json:"enforce_corporate_domains"`
	CorporateEmailDomains   string `gorm:"type:text" json:"corporate_email_domains"`
	AllowedWorkspaceIDs     string `gorm:"type:text" json:"allowed_workspace_ids"`
	CorporateBlockMessage   string `gorm:"type:text" json:"corporate_block_message"`
	CorporateTargetWebsites string `gorm:"type:text" json:"corporate_target_websites"`
	PolicyVersion           int    `json:"policy_version"`

	// Clipboard, Drag-and-Drop & Download Data Governance
	BlockClipboard           bool   `json:"block_clipboard"`
	BlockDragDrop            bool   `json:"block_drag_drop"`
	BlockDownload            bool   `json:"block_download"`
	GovernanceTargetWebsites string `gorm:"type:text" json:"governance_target_websites"`
	GovernanceBlockMessage   string `gorm:"type:text" json:"governance_block_message"`
	UploadTargetWebsites     string `gorm:"type:text" json:"upload_target_websites"`
	ClipboardTargetWebsites  string `gorm:"type:text" json:"clipboard_target_websites"`
	DragDropTargetWebsites   string `gorm:"type:text" json:"drag_drop_target_websites"`
	DownloadTargetWebsites   string `gorm:"type:text" json:"download_target_websites"`
	ClipboardBlockMessage    string `gorm:"type:text" json:"clipboard_block_message"`
	DragDropBlockMessage     string `gorm:"type:text" json:"drag_drop_block_message"`
	DownloadBlockMessage     string `gorm:"type:text" json:"download_block_message"`

	// File Extension & Type Controls
	BlockFileExtension          bool   `json:"block_file_extension"`
	FileExtensionMode           string `gorm:"type:varchar(32)" json:"file_extension_mode"` // "block_listed" | "allow_listed"
	RestrictedFileExtensions    string `gorm:"type:text" json:"restricted_file_extensions"` // e.g. ".pdf,.docx,.xlsx,.exe"
	AllowedFileExtensions       string `gorm:"type:text" json:"allowed_file_extensions"`
	FileExtensionBlockMessage   string `gorm:"type:text" json:"file_extension_block_message"`
	FileExtensionTargetWebsites string `gorm:"type:text" json:"file_extension_target_websites"`

	// Screenshot & Screen Capture Protection
	BlockScreenshot          bool   `json:"block_screenshot"`
	ScreenshotBlockMessage   string `gorm:"type:text" json:"screenshot_block_message"`
	ScreenshotTargetWebsites string `gorm:"type:text" json:"screenshot_target_websites"`

	// Local Ollama AI Deep Inspection (Hybrid Text & Vision DLP)
	EnableOllamaInspection         bool   `json:"enable_ollama_inspection"`
	OllamaInspectionTargetWebsites string `gorm:"type:text" json:"ollama_inspection_target_websites"`
	OllamaBlockMessage             string `gorm:"type:text" json:"ollama_block_message"`
	// Prompt Optimization: when Ollama is ON, long prompts are summarized before site send.
	EnablePromptOptimization bool `json:"enable_prompt_optimization"`

	UpdatedAt time.Time `json:"updated_at"`
}

// AuthorizeAISessionRequest specifies an inbound session authorization query from an extension or agent.
type AuthorizeAISessionRequest struct {
	Action        string `json:"action"`
	Provider      string `json:"provider"`
	EmailDomain   string `json:"email_domain"`
	UserEmail     string `json:"user_email,omitempty"`
	WorkspaceID   string `json:"workspace_id,omitempty"`
	PageURL       string `json:"page_url,omitempty"`
	PolicyVersion int    `json:"policy_version,omitempty"`
}

// AuthorizeAISessionResponse returns the policy decision for the employee session.
type AuthorizeAISessionResponse struct {
	Decision      string `json:"decision"`       // "allow" | "block"
	ReasonCode    string `json:"reason_code"`    // "APPROVED_WORKSPACE", "POLICY_NOT_ENFORCED", "UNAUTHORIZED_DOMAIN", "UNAUTHORIZED_WORKSPACE"
	Message       string `json:"message"`        // human readable explanation
	PolicyVersion int    `json:"policy_version"` // active policy version
}

type BrowserTargetWebsite struct {
	ID           string `gorm:"primaryKey;type:varchar(128)" json:"id"`
	Domain       string `gorm:"type:varchar(255);index" json:"domain"` // uniqueness is (domain, scope_type, scope_id) in CreateTarget
	PlatformName string `json:"platform_name"`
	Monitored    bool   `json:"monitored"`
	// BlockSite: when true, Guard blocks opening the whole website (not only prompts).
	BlockSite bool `json:"block_site"`
	// AppsMonitorEnabled: default OFF. When true, desktop AI apps for this domain are monitored by the EXE.
	// When false (default), ChatGPT/Claude/… desktop apps are left alone (browser toggles unchanged).
	AppsMonitorEnabled bool   `gorm:"column:apps_monitor_enabled;default:false" json:"apps_monitor_enabled"`
	// BlockApp: Target Apps "Block" — locks ONLY the desktop app for this domain.
	// Independent of BlockSite: blocking the app never blocks the website in a browser.
	BlockApp bool `gorm:"column:block_app;default:false" json:"block_app"`
	// Gemini Ask (Ask Gemini side panel inside Chrome) — its own Monitor/Block, separate from
	// the website (Monitored/BlockSite) and the desktop app (AppsMonitorEnabled/BlockApp).
	AskMonitorEnabled bool `gorm:"column:ask_monitor_enabled;default:false" json:"ask_monitor_enabled"`
	BlockAsk          bool `gorm:"column:block_ask;default:false" json:"block_ask"`
	InterceptedCount   int64  `json:"intercepted_count"`
	Status             string `json:"status"` // "MONITORED", "PAUSED", "BLOCKED"
	ReplyBotEnabled    bool   `json:"reply_bot_enabled"`
	ReplyBotProvider   string `json:"reply_bot_provider"`
	ReplyBotModel      string `json:"reply_bot_model"`
	// ReplyBotMode: "violations" (default) = reply only on Guard BLOCK;
	// "all" = answer every intercepted prompt via Reply Bot (never forward to the site AI).
	ReplyBotMode string `json:"reply_bot_mode"`
	// ParentID: related host nested under another Target Website. Empty = top-level domain.
	ParentID string `gorm:"type:varchar(128);index" json:"parent_id"`
	// HostRole: admin label — "ui" | "chat" | "file" | "" (auto). Drives proxy intercept path.
	HostRole string `json:"host_role"`
	// ScopeType/ScopeID: common = everyone; otherwise assigned to that governance entity only.
	ScopeType  string    `gorm:"type:varchar(32);index;default:common" json:"scope_type"`
	ScopeID    string    `gorm:"type:varchar(191);index" json:"scope_id"`
	ScopeLabel string    `json:"scope_label"`
	CreatedAt  time.Time `json:"created_at"`
}

func (BrowserAILog) TableName() string {
	return "browser_ai_logs"
}

func (BrowserGuardRule) TableName() string {
	return "browser_guard_rules"
}

func (BrowserControlSettings) TableName() string {
	return "browser_control_settings"
}

func (BrowserTargetWebsite) TableName() string {
	return "browser_target_websites"
}

func (BrowserAIAgent) TableName() string {
	return "browser_ai_agents"
}

func (BrowserAIAgentSettings) TableName() string {
	return "browser_ai_agent_settings"
}

func (BrowserAIAgentExtensionStatusEvent) TableName() string {
	return "browser_ai_agent_extension_status_events"
}

const BrowserControlSettingsID = "browser-controls-default"

// NormalizeDomain cleans values like "https://www.example.com/", "*.example.com" or
// "example.com." -> "example.com" (same rules as the Guard). Unicode names become punycode.
// Returns "" when the value cannot be a host, so it is rejected instead of silently
// missing from proxy.pac.
func NormalizeDomain(raw string) string {
	domain := cleanDomainInput(raw)
	if domain == "" {
		return ""
	}
	if ip := net.ParseIP(domain); ip != nil {
		return domain
	}
	if ascii, err := idna.Lookup.ToASCII(domain); err == nil && ascii != "" {
		domain = ascii
	}
	if !pacHostSafe.MatchString(domain) || strings.Contains(domain, "..") {
		return ""
	}
	return domain
}

// normalizePolicyTargetWebsites cleans Browser Settings target lists.
// Preserves "none" / "all" / "*"; every other token is NormalizeDomain'd so
// https://www.x.com/path never breaks enforcement matching.
func normalizePolicyTargetWebsites(raw string) string {
	s := strings.TrimSpace(raw)
	if s == "" {
		return "none"
	}
	lower := strings.ToLower(s)
	if lower == "none" || lower == "all" || lower == "*" {
		return lower
	}
	parts := strings.FieldsFunc(s, func(r rune) bool {
		return r == ',' || r == ';' || r == '\n' || r == '\r'
	})
	out := make([]string, 0, len(parts))
	seen := map[string]bool{}
	for _, p := range parts {
		d := NormalizeDomain(p)
		if d == "" || seen[d] {
			continue
		}
		seen[d] = true
		out = append(out, d)
	}
	if len(out) == 0 {
		return "none"
	}
	return strings.Join(out, ", ")
}

func cleanDomainInput(raw string) string {
	domain := strings.TrimSpace(strings.ToLower(raw))
	if domain == "" {
		return ""
	}
	if i := strings.Index(domain, "://"); i >= 0 {
		domain = domain[i+3:]
	}
	domain = strings.Split(domain, "/")[0]
	domain = strings.Split(domain, "?")[0]
	domain = strings.Split(domain, "#")[0]
	if strings.HasPrefix(domain, "[") {
		if end := strings.Index(domain, "]"); end > 0 {
			domain = domain[1:end]
		}
	} else if i := strings.LastIndex(domain, ":"); i > 0 {
		// strip port, but keep IPv6 handled above
		maybePort := domain[i+1:]
		if maybePort != "" && strings.Trim(maybePort, "0123456789") == "" {
			domain = domain[:i]
		}
	}
	domain = strings.TrimLeft(strings.TrimSpace(domain), "*@.")
	domain = strings.TrimPrefix(domain, "www.")
	domain = strings.TrimLeft(domain, "*@.")
	domain = strings.TrimRight(domain, ".")
	return strings.TrimSpace(domain)
}

// StripInvisibleRunes removes zero-width formatting characters (U+200B..U+200F, U+202A..U+202E, U+2060..U+206F, U+FEFF)
// and normalizes non-breaking spaces (U+00A0) to ASCII spaces.
func StripInvisibleRunes(s string) string {
	if s == "" {
		return ""
	}
	var b strings.Builder
	for _, r := range s {
		if (r >= 0x200B && r <= 0x200F) || (r >= 0x202A && r <= 0x202E) || (r >= 0x2060 && r <= 0x206F) || r == 0xFEFF {
			continue
		}
		if r == 0x00A0 {
			b.WriteRune(' ')
			continue
		}
		b.WriteRune(r)
	}
	return strings.TrimSpace(b.String())
}

// SanitizeDBString strips NUL bytes (0x00) which PostgreSQL strictly rejects in
// text/varchar columns (SQLSTATE 22021) and ensures valid UTF-8 encoding.
func SanitizeDBString(s string) string {
	if s == "" {
		return ""
	}
	s = StripInvisibleRunes(s)
	if strings.ContainsRune(s, '\x00') {
		s = strings.ReplaceAll(s, "\x00", "")
	}
	return strings.ToValidUTF8(s, "")
}

// SafePromptPreview generates a clean preview truncated safely by runes (not bytes)
// to prevent corrupting multi-byte UTF-8 sequences (Tamil, Chinese, Japanese, emojis, etc.).
func SafePromptPreview(s string, maxRunes int) string {
	s = SanitizeDBString(s)
	r := []rune(s)
	if len(r) <= maxRunes {
		return s
	}
	if maxRunes > 3 {
		return string(r[:maxRunes-3]) + "..."
	}
	return string(r[:maxRunes])
}

type BrowserAIManager struct {
	db       *gorm.DB
	migrated bool
	mu       sync.RWMutex
	// scopeColumnsOnce — ensureGovernanceScopeColumns does HasColumn/HasIndex +
	// UPDATE backfills. Running that on every agent /rules|/controls poll was
	// locking remote Postgres for ~10s and starving Guard Target/rules refresh.
	scopeColumnsOnce   sync.Once
	targetAppsOnce     sync.Once
	activeRules        []BrowserGuardRule
	activeRulesAt      time.Time
	targetsCache       []BrowserTargetWebsite
	targetsCacheAt     time.Time
	targetsLoad        sync.Mutex
	controlsCache      *BrowserControlSettings
	controlsCacheAt    time.Time
	controlsLoad       sync.Mutex
	controlOverrides   []BrowserControlSettings
	controlOverridesAt time.Time
	agentScopeCache    map[string]agentScopeCacheEntry
	logsCountKey       string
	logsCountTotal     int64
	logsCountAt        time.Time
	// promptPersistMu serializes caption/dedup/create so one Send cannot become two rows
	// while the remote DB round trip is still in flight.
	promptPersistMu    sync.Mutex
	recentPromptLogs   []BrowserAILog
	recentPromptWarmAt time.Time
	logsPageMu         sync.RWMutex
	logsPageKey        string
	logsPage           []BrowserAILog
	logsPageTotal      int64
	logsPageGen        uint64
	logsPageStamp      uint64
	logsPageReady      bool
	agentIdentCache    agentIdentities
	agentIdentAt       time.Time
	orgCache           map[string]orgCacheEntry
}

type agentScopeCacheEntry struct {
	email     string
	username  string
	upn       string
	adDomain  string
	domainUser string
	pinned    bool
	at        time.Time
}

type orgCacheEntry struct {
	org *AgentOrgContext
	at  time.Time
}

var (
	browserAIDBMigrated sync.Map
)

func NewBrowserAIManager(db *gorm.DB) *BrowserAIManager {
	m := &BrowserAIManager{db: db, recentPromptWarmAt: time.Now()}
	if db != nil {
		if _, ok := browserAIDBMigrated.Load(db); ok {
			m.migrated = true
		} else {
			_ = m.AutoMigrate(context.Background())
		}
	}
	return m
}

func (m *BrowserAIManager) SetDB(db *gorm.DB) {
	m.mu.Lock()
	m.db = db
	needsMigrate := !m.migrated && db != nil
	if db != nil {
		if _, ok := browserAIDBMigrated.Load(db); ok {
			m.migrated = true
			needsMigrate = false
		}
	}
	m.mu.Unlock()

	if needsMigrate {
		if err := m.AutoMigrate(context.Background()); err != nil {
			log.Printf("browser AI schema migrate failed: %v", err)
		}
	}
}

func (m *BrowserAIManager) SchemaReady() bool {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return m.db != nil && m.migrated
}

func (m *BrowserAIManager) GetDB() *gorm.DB {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return m.db
}

// ensureBrowserTargetColumns adds Target Website columns that may be missing on
// older Postgres/Oracle databases (GORM AutoMigrate can be skipped after first boot).
// Idempotent on Postgres (IF NOT EXISTS) and Oracle (HasColumn + ignorable ORA duplicate).
func (m *BrowserAIManager) ensureBrowserTargetColumns(ctx context.Context) {
	db := m.GetDB()
	if db == nil {
		return
	}
	dbi := db.WithContext(ctx)
	// Field name = Go struct field; works for postgres + oracle via GORM migrator.
	if err := addColumnIfNotExists(dbi, nil, &BrowserTargetWebsite{}, "AppsMonitorEnabled"); err != nil {
		log.Printf("[BrowserAI] ensure apps_monitor_enabled column: %v", err)
	}
	for _, f := range []string{"BlockApp", "AskMonitorEnabled", "BlockAsk"} {
		if err := addColumnIfNotExists(dbi, nil, &BrowserTargetWebsite{}, f); err != nil {
			log.Printf("[BrowserAI] ensure target column %s: %v", f, err)
		}
	}
	m.ensureGovernanceScopeColumns(ctx)
	m.ensureBrowserTargetAppSchema(ctx)
}

func (m *BrowserAIManager) ensureGovernanceScopeColumns(ctx context.Context) {
	if m == nil {
		return
	}
	db := m.GetDB()
	if db == nil {
		return
	}
	m.scopeColumnsOnce.Do(func() {
		// Prefer Background so a canceled HTTP ctx does not abort column ensure mid-flight.
		dbi := db.WithContext(context.Background())
		for _, pair := range []struct {
			model any
			field string
		}{
			{&BrowserTargetWebsite{}, "ScopeType"},
			{&BrowserTargetWebsite{}, "ScopeID"},
			{&BrowserTargetWebsite{}, "ScopeLabel"},
			{&BrowserGuardRule{}, "ScopeType"},
			{&BrowserGuardRule{}, "ScopeID"},
			{&BrowserGuardRule{}, "ScopeLabel"},
			{&BrowserControlSettings{}, "ScopeType"},
			{&BrowserControlSettings{}, "ScopeID"},
			{&BrowserControlSettings{}, "ScopeLabel"},
			{&BrowserControlSettings{}, "OverriddenFields"},
		} {
			if err := addColumnIfNotExists(dbi, nil, pair.model, pair.field); err != nil {
				log.Printf("[BrowserAI] ensure governance scope column %s: %v", pair.field, err)
			}
		}
		// Backfill empty scope_type → common so existing rows stay global.
		_ = dbi.Model(&BrowserTargetWebsite{}).Where("scope_type = '' OR scope_type IS NULL").Update("scope_type", ScopeCommon).Error
		_ = dbi.Model(&BrowserGuardRule{}).Where("scope_type = '' OR scope_type IS NULL").Update("scope_type", ScopeCommon).Error
		_ = dbi.Model(&BrowserControlSettings{}).Where("id = ? AND (scope_type = '' OR scope_type IS NULL)", BrowserControlSettingsID).
			Updates(map[string]any{"scope_type": ScopeCommon, "scope_id": "", "scope_label": "Common"}).Error
		_ = dbi.Model(&BrowserTargetWebsite{}).Where("scope_type = ? AND (scope_label = '' OR scope_label IS NULL)", ScopeCommon).
			Update("scope_label", "Common").Error
		_ = dbi.Model(&BrowserGuardRule{}).Where("scope_type = ? AND (scope_label = '' OR scope_label IS NULL)", ScopeCommon).
			Update("scope_label", "Common").Error
		// Drop legacy global unique on domain across all DB dialects (Postgres/SQLite/MySQL/Oracle/SQLServer).
		// Same domain must be storeable once per scope (common vs user X).
		mg := dbi.Migrator()
		for _, oldIdx := range []string{
			"idx_browser_target_websites_domain",
			"uni_browser_target_websites_domain",
		} {
			if mg.HasIndex(&BrowserTargetWebsite{}, oldIdx) {
				_ = mg.DropIndex(&BrowserTargetWebsite{}, oldIdx)
			}
		}
		for _, idx := range []struct {
			model any
			name  string
			ddl   string
		}{
			{
				&BrowserTargetWebsite{},
				"idx_browser_target_websites_domain_nonunique",
				`CREATE INDEX IF NOT EXISTS idx_browser_target_websites_domain_nonunique ON browser_target_websites(domain)`,
			},
			{
				&BrowserTargetWebsite{},
				"uq_browser_target_websites_domain_scope",
				`CREATE UNIQUE INDEX IF NOT EXISTS uq_browser_target_websites_domain_scope ON browser_target_websites(domain, scope_type, scope_id)`,
			},
			{
				&BrowserTargetWebsite{},
				"idx_browser_target_websites_scope",
				`CREATE INDEX IF NOT EXISTS idx_browser_target_websites_scope ON browser_target_websites(scope_type, scope_id)`,
			},
			{
				&BrowserGuardRule{},
				"idx_browser_guard_rules_scope",
				`CREATE INDEX IF NOT EXISTS idx_browser_guard_rules_scope ON browser_guard_rules(scope_type, scope_id)`,
			},
			{
				&BrowserControlSettings{},
				"idx_browser_control_settings_scope",
				`CREATE INDEX IF NOT EXISTS idx_browser_control_settings_scope ON browser_control_settings(scope_type, scope_id)`,
			},
		} {
			if mg.HasIndex(idx.model, idx.name) {
				continue
			}
			if err := dbdialect.SafeExec(dbi, idx.ddl).Error; err != nil {
				log.Printf("[BrowserAI] ensure governance scope index %s: %v", idx.name, err)
			}
		}
	})
}

func (m *BrowserAIManager) AutoMigrate(ctx context.Context) error {
	m.mu.Lock()
	if m.migrated {
		m.mu.Unlock()
		// Still ensure new Target columns (Apps Monitor) on already-booted DBs.
		m.ensureBrowserTargetColumns(ctx)
		return nil
	}
	db := m.db
	m.mu.Unlock()

	if db == nil {
		return nil
	}

	if _, ok := browserAIDBMigrated.Load(db); ok {
		m.mu.Lock()
		m.migrated = true
		m.mu.Unlock()
		m.ensureBrowserTargetColumns(ctx)
		return nil
	}

	err := db.WithContext(ctx).AutoMigrate(
		&BrowserAILog{},
		&BrowserAISearchLog{},
		&BrowserGuardRule{},
		&BrowserControlSettings{},
		&BrowserTargetWebsite{},
		&BrowserTargetApp{},
		&BrowserAIAgent{},
		&BrowserAIAgentExtensionStatusEvent{},
		&BrowserAIAgentSettings{},
		&BrowserGuardFleetConfig{},
		&BrowserAIWarningEmailLog{},
		&BrowserGuardRebuildLog{},
		&BrowserAILicenseRecord{},
		&BrowserAIInstallRecord{},
		&BrowserAIAttachmentBlob{},
		&BrowserAIUninstallLockout{},
	)
	if err != nil {
		return err
	}
	// MySQL/MariaDB: TEXT caps at 64 KB; Browser AI prompts, licenses and rule payloads can be larger.
	if werr := dbdialect.WidenAllMySQLTextColumns(db.WithContext(ctx)); werr != nil {
		log.Printf("[BrowserAI] widen TEXT columns to LONGTEXT: %v", werr)
	}
	m.ensureBrowserTargetColumns(ctx)
	m.ensureBrowserTargetAppSchema(ctx)

	// Seed default browser control settings if missing
	var ctrl BrowserControlSettings
	if err := db.WithContext(ctx).Where("id = ?", BrowserControlSettingsID).First(&ctrl).Error; err != nil {
		_ = db.WithContext(ctx).Create(&BrowserControlSettings{
			ID:                  BrowserControlSettingsID,
			Enabled:             true,
			BlockUpload:         false,
			AttachmentRetention: "1h",
			UpdatedAt:           time.Now(),
		}).Error
	}

	var agentSettings BrowserAIAgentSettings
	if err := db.WithContext(ctx).Where("id = ?", BrowserAIAgentSettingsID).First(&agentSettings).Error; err != nil {
		_ = db.WithContext(ctx).Create(&BrowserAIAgentSettings{
			ID:                  BrowserAIAgentSettingsID,
			RequireUninstallKey: true,
			UpdatedAt:           time.Now(),
		}).Error
	}

	var fleet BrowserGuardFleetConfig
	if err := db.WithContext(ctx).Where("id = ?", BrowserGuardFleetConfigID).First(&fleet).Error; err != nil {
		_ = db.WithContext(ctx).Create(&BrowserGuardFleetConfig{
			ID:               BrowserGuardFleetConfigID,
			DefaultProxyAddr: defaultProxyAddrFromEnv(),
			PacAdvertiseAddr: defaultProxyAddrFromEnv(),
			ServerModePolicy: "endpoint_default",
			ListenHostPolicy: "127.0.0.1",
			PacSyncSeconds:   3,
			AgentTypeDefault: "endpoint",
			UpdatedAt:        time.Now(),
		}).Error
	}

	// Do NOT seed default guard rules.
	// Proxy applies only rules the admin adds in Guard Rules.

	// Do NOT seed default target websites.
	// Proxy only monitors domains the admin adds in Target Websites.

	browserAIDBMigrated.Store(db, true)
	m.mu.Lock()
	m.migrated = true
	m.mu.Unlock()
	return nil
}

func (m *BrowserAIManager) GetLogs(ctx context.Context, platform, status, action, search string, limit, offset int) ([]BrowserAILog, int64, error) {
	return m.GetLogsForAgent(ctx, "", "", platform, status, action, search, limit, offset)
}

// GetLogsForAgent is GetLogs scoped to one Guard (agent_id, or hostname for rows without an id).
// Empty agentID and hostname means all agents.
func (m *BrowserAIManager) GetLogsForAgent(ctx context.Context, agentID, hostname, platform, status, action, search string, limit, offset int) ([]BrowserAILog, int64, error) {
	var logs []BrowserAILog
	var total int64

	db := m.GetDB()
	if db == nil {
		return nil, 0, fmt.Errorf("browser AI database is not connected")
	}

	query := db.WithContext(ctx).Model(&BrowserAILog{})
	agentID = strings.TrimSpace(agentID)
	hostname = strings.ToLower(strings.TrimSpace(hostname))
	switch {
	case agentID != "" && hostname != "":
		query = query.Where("agent_id = ? OR ((agent_id IS NULL OR agent_id = '') AND LOWER(agent_hostname) = ?)", agentID, hostname)
	case agentID != "":
		query = query.Where("agent_id = ?", agentID)
	case hostname != "":
		query = query.Where("LOWER(agent_hostname) = ?", hostname)
	}

	if platform != "" && strings.ToLower(platform) != "all" {
		pLower := strings.ToLower(platform)
		query = query.Where("LOWER(platform) = ? OR LOWER(domain) = ?", pLower, pLower)
	}
	if status != "" && strings.ToLower(status) != "all" {
		if strings.ToLower(status) == "blocked" {
			query = query.Where("LOWER(action) = ?", "blocked")
		} else if strings.ToLower(status) == "allowed" {
			query = query.Where("LOWER(action) = ?", "allowed")
		} else {
			query = query.Where("LOWER(status) LIKE ?", "%"+strings.ToLower(status)+"%")
		}
	}
	if action != "" && strings.ToLower(action) != "all" {
		switch strings.ToLower(strings.TrimSpace(action)) {
		case "siteblocked", "site_blocked", "site blocked":
			// Full-site lock logs (Target Websites → Block entire website), not DLP prompt blocks.
			query = query.Where(
				lowerCol(db, "user_prompt_full")+" LIKE ? OR "+lowerCol(db, "user_prompt_preview")+" LIKE ? OR LOWER(rule_triggered) = ? OR LOWER(predicted_category) = ?",
				"%[site blocked]%",
				"%[site blocked]%",
				"block entire website",
				"site_block",
			)
		case "redacted", "redact":
			query = query.Where(
				"LOWER(action) IN ('redacted', 'redact') OR "+lowerCol(db, "user_prompt_full")+" LIKE '%[redacted]%' OR "+lowerCol(db, "user_prompt_preview")+" LIKE '%[redacted]%'",
			)
		case "allowed":
			query = query.Where(
				"LOWER(action) = 'allowed' AND "+lowerCol(db, "user_prompt_full")+" NOT LIKE '%[redacted]%' AND "+lowerCol(db, "user_prompt_preview")+" NOT LIKE '%[redacted]%'",
			)
		default:
			query = query.Where("LOWER(action) = ?", strings.ToLower(action))
		}
	}
	if search != "" {
		s := "%" + strings.ToLower(search) + "%"
		query = query.Where(
			lowerCol(db, "user_prompt_full")+" LIKE ? OR LOWER(platform) LIKE ? OR LOWER(domain) LIKE ? OR LOWER(client_ip) LIKE ? OR LOWER(rule_triggered) LIKE ? OR LOWER(agent_id) LIKE ? OR LOWER(agent_hostname) LIKE ? OR agent_id IN (?)",
			s, s, s, s, s, s, s, agentIDsMatchingIdentity(ctx, db, s),
		)
	}

	if limit <= 0 {
		limit = 50
	}
	pageKey := strings.Join([]string{agentID, hostname, platform, status, action, search, strconv.Itoa(limit), strconv.Itoa(offset)}, "\x1f")
	m.logsPageMu.RLock()
	if m.logsPageReady && m.logsPageKey == pageKey && m.logsPageGen == m.logsPageStamp {
		logs = append([]BrowserAILog(nil), m.logsPage...)
		total = m.logsPageTotal
		m.logsPageMu.RUnlock()
		return logs, total, nil
	}
	startStamp := m.logsPageStamp
	m.logsPageMu.RUnlock()

	countKey := strings.Join([]string{agentID, hostname, platform, status, action, search}, "\x1f")
	m.mu.RLock()
	countHit := m.logsCountKey == countKey && time.Since(m.logsCountAt) < 15*time.Second
	if countHit {
		total = m.logsCountTotal
	}
	m.mu.RUnlock()

	var countErr error
	var findErr error
	var wg sync.WaitGroup
	if !countHit {
		wg.Add(1)
		go func() {
			defer wg.Done()
			countErr = query.Session(&gorm.Session{}).Count(&total).Error
		}()
	}
	wg.Add(1)
	go func() {
		defer wg.Done()
		findErr = query.Session(&gorm.Session{}).Order("timestamp DESC").Limit(limit).Offset(offset).Find(&logs).Error
	}()
	wg.Wait()
	if countErr != nil {
		return nil, 0, countErr
	}
	if !countHit {
		m.mu.Lock()
		m.logsCountKey = countKey
		m.logsCountTotal = total
		m.logsCountAt = time.Now()
		m.mu.Unlock()
	}

	err := findErr
	if err == nil {
		ids := make([]string, 0, len(logs))
		hosts := make([]string, 0, len(logs))
		for i := range logs {
			ids = append(ids, logs[i].AgentID)
			hosts = append(hosts, logs[i].AgentHostname)
		}
		idents := m.cachedAgentIdentities(ctx, db, ids, hosts)
		for i := range logs {
			ident := idents.lookup(logs[i].AgentID, logs[i].AgentHostname)
			logs[i].UserEmail = ident.Email
			logs[i].AgentUser = ident.User
			if logs[i].AgentUser == "" {
				// Agent row gone: fall back to the identity captured on the log itself.
				logs[i].AgentUser = strings.TrimSpace(logs[i].DomainUser)
				if logs[i].AgentUser == "" {
					logs[i].AgentUser = strings.TrimSpace(logs[i].ADUpn)
				}
			}
			if logs[i].PromptTokens == 0 && logs[i].EstTokens > 0 {
				logs[i].PromptTokens = logs[i].EstTokens
			}
			if logs[i].TotalTokens == 0 {
				logs[i].TotalTokens = logs[i].PromptTokens + logs[i].CompletionTokens
			}
			if logs[i].Cost == 0 && (logs[i].TotalTokens > 0 || logs[i].AudioDurationSec > 0) {
				logs[i].Cost = CalculateBrowserAICost(logs[i].Platform, logs[i].Domain, logs[i].PromptTokens, logs[i].CompletionTokens, logs[i].AudioDurationSec)
			}
			if !strings.EqualFold(logs[i].Action, "blocked") &&
				(strings.Contains(strings.ToUpper(logs[i].UserPromptFull), "[REDACTED]") ||
					strings.Contains(strings.ToUpper(logs[i].UserPromptPreview), "[REDACTED]")) {
				logs[i].Action = "Redacted"
				if strings.HasPrefix(logs[i].Status, "Allowed") || logs[i].Status == "" {
					logs[i].Status = "Redacted (Confidential Data Pre-Redacted)"
				}
			}
		}
	}
	if err == nil {
		m.logsPageMu.RLock()
		unchanged := m.logsPageStamp == startStamp
		m.logsPageMu.RUnlock()
		if unchanged {
			m.storeLogsPage(pageKey, logs, total)
		}
	}
	return logs, total, err
}

// BrowserAILogStats are whole-table aggregates for the Browser AI overview cards.
type BrowserAILogStats struct {
	Total    int64 `json:"total"`
	Blocked  int64 `json:"blocked"`
	Warned   int64 `json:"warned"` // Redacted + Warned
	HighRisk int64 `json:"high_risk"`
	AvgRisk  int   `json:"avg_risk"`
}

// BrowserAINamedCount is a label/count pair for dashboard breakdowns.
type BrowserAINamedCount struct {
	Name  string `json:"name"`
	Count int64  `json:"count"`
}

// BrowserAIUserRank is a per-user ranking row for usage / risk charts.
type BrowserAIUserRank struct {
	Label    string `json:"label"`
	Username string `json:"username,omitempty"`
	Email    string `json:"email,omitempty"`
	Hostname string `json:"hostname,omitempty"`
	AgentID  string `json:"agent_id,omitempty"`
	Prompts  int64  `json:"prompts"`
	Tokens   int64  `json:"tokens"`
	Blocked  int64  `json:"blocked"`
	Redacted int64  `json:"redacted"`
	Leaks    int64  `json:"leaks"`
	HighRisk int64  `json:"high_risk"`
	AvgRisk  int    `json:"avg_risk"`
	MaxRisk  int    `json:"max_risk"`
}

// BrowserAIVolumeBucket is one time-bucket of intercepted prompt volume.
type BrowserAIVolumeBucket struct {
	Timestamp time.Time `json:"timestamp"`
	Total     int64     `json:"total"`
	Blocked   int64     `json:"blocked"`
	Redacted  int64     `json:"redacted"`
	Allowed   int64     `json:"allowed"`
}

// BrowserAIHourlyBucket is activity by hour-of-day (0–23).
type BrowserAIHourlyBucket struct {
	Hour  int   `json:"hour"`
	Count int64 `json:"count"`
}

// BrowserAIOverviewDashboard is the report-style Overview payload.
type BrowserAIOverviewDashboard struct {
	Window   string `json:"window"`
	Platform string `json:"platform,omitempty"`

	Total       int64   `json:"total"`
	Blocked     int64   `json:"blocked"`
	Redacted    int64   `json:"redacted"`
	Warned      int64   `json:"warned"`
	Allowed     int64   `json:"allowed"`
	HighRisk    int64   `json:"high_risk"`
	AvgRisk     int     `json:"avg_risk"`
	TotalTokens int64   `json:"total_tokens"`
	TotalCost   float64 `json:"total_cost"`
	UniqueUsers int64   `json:"unique_users"`
	LeakEvents  int64   `json:"leak_events"`

	AgentsOnline         int64 `json:"agents_online"`
	AgentsOffline        int64 `json:"agents_offline"`
	AgentsPaused         int64 `json:"agents_paused"`
	AgentsUninstalled    int64 `json:"agents_uninstalled"`
	AgentsTampered       int64 `json:"agents_tampered"`
	UninstallAttempts    int64 `json:"uninstall_attempts"`
	ExtensionsConnected  int64 `json:"extensions_connected"`

	// Client-facing report extras
	PostureScore         int        `json:"posture_score"`          // 0–100 executive health
	NeedsReview          int64      `json:"needs_review"`           // high-risk but Allowed (monitor-only)
	SensitiveEvents      int64      `json:"sensitive_events"`       // CONFIDENTIAL / UNSCANNED / PII / legacy leak-secret categories
	FileUploads          int64      `json:"file_uploads"`
	FileBlocked          int64      `json:"file_blocked"`
	LastActivityAt       *time.Time `json:"last_activity_at,omitempty"`
	PrevTotal            int64      `json:"prev_total"`
	PrevBlocked          int64      `json:"prev_blocked"`
	PrevHighRisk         int64      `json:"prev_high_risk"`
	PrevAvgRisk          int        `json:"prev_avg_risk"`
	HasPriorPeriod       bool       `json:"has_prior_period"`

	Platforms  []BrowserAINamedCount   `json:"platforms"`
	Categories []BrowserAINamedCount   `json:"categories"`
	Actions    []BrowserAINamedCount   `json:"actions"`
	RiskBands  []BrowserAINamedCount   `json:"risk_bands"`
	Monitors   []BrowserAIMonitorStat  `json:"monitors"`  // Browser vs App
	Channels   []BrowserAINamedCount   `json:"channels"`  // prompt / clipboard / file / …
	Domains    []BrowserAINamedCount   `json:"domains"`
	TopRules   []BrowserAINamedCount   `json:"top_rules"` // policy / rule hits
	TopUsers   []BrowserAIUserRank     `json:"top_users"`
	TopLeakers []BrowserAIUserRank     `json:"top_leakers"`
	Volume     []BrowserAIVolumeBucket `json:"volume"`
	Hourly     []BrowserAIHourlyBucket `json:"hourly"`
	BucketSecs int64                   `json:"bucket_secs"`
}

// BrowserAIMonitorStat is Browser vs App (desktop EXE) activity.
type BrowserAIMonitorStat struct {
	Name     string `json:"name"` // "Browser" | "App"
	Prompts  int64  `json:"prompts"`
	Blocked  int64  `json:"blocked"`
	Redacted int64  `json:"redacted"`
	HighRisk int64  `json:"high_risk"`
	Tokens   int64  `json:"tokens"`
	AvgRisk  int    `json:"avg_risk"`
}

// GetLogStats aggregates every prompt log (not just the current page) for the overview.
func (m *BrowserAIManager) GetLogStats(ctx context.Context) (BrowserAILogStats, error) {
	var out BrowserAILogStats
	db := m.GetDB()
	if db == nil {
		return out, fmt.Errorf("browser AI database is not connected")
	}
	var row struct {
		Total    int64
		Blocked  int64
		Warned   int64
		HighRisk int64
		AvgRisk  *float64
	}
	err := db.WithContext(ctx).Model(&BrowserAILog{}).Select(fmt.Sprintf(`
		COUNT(*) AS total,
		COALESCE(SUM(%s), 0) AS blocked,
		COALESCE(SUM(CASE WHEN LOWER(action) IN ('redacted', 'warned') OR (LOWER(action) = 'allowed' AND (UPPER(user_prompt_full) LIKE '%%[REDACTED]%%' OR UPPER(user_prompt_preview) LIKE '%%[REDACTED]%%')) THEN 1 ELSE 0 END), 0) AS warned,
		COALESCE(SUM(CASE WHEN risk_score >= 70 OR UPPER(predictive_risk) IN ('HIGH', 'CRITICAL') THEN 1 ELSE 0 END), 0) AS high_risk,
		AVG(CASE WHEN risk_score > 0 THEN risk_score ELSE 10 END) AS avg_risk`, browserAIBlockedCaseExpr())).Scan(&row).Error
	if err != nil {
		return out, err
	}
	out = BrowserAILogStats{Total: row.Total, Blocked: row.Blocked, Warned: row.Warned, HighRisk: row.HighRisk}
	if row.AvgRisk != nil && row.Total > 0 {
		out.AvgRisk = int(*row.AvgRisk + 0.5)
	}
	return out, nil
}

func browserAIOverviewUserKeyExpr() string {
	// Stable grouping key: prefer agent_id so we can join Guard identity (username/email).
	return `COALESCE(NULLIF(TRIM(agent_id), ''), NULLIF(TRIM(ad_upn), ''), NULLIF(TRIM(domain_user), ''), NULLIF(TRIM(agent_hostname), ''), 'unknown')`
}

func browserAIOverviewUserLabelExpr() string {
	// Human-readable fallback when agent join has no contact email / username.
	return `COALESCE(NULLIF(TRIM(ad_upn), ''), NULLIF(TRIM(domain_user), ''), NULLIF(TRIM(agent_hostname), ''), NULLIF(TRIM(agent_id), ''), 'unknown')`
}

func browserAIHighRiskCaseExpr() string {
	// Risk-score driven — works even when action is Allowed (monitor-only).
	return `CASE WHEN COALESCE(risk_score, 0) >= 70 OR UPPER(COALESCE(predictive_risk, '')) IN ('HIGH', 'CRITICAL') THEN 1 ELSE 0 END`
}

// browserAIBlockedCaseExpr counts Blocked plus Verification Failed (Insights parity).
func browserAIBlockedCaseExpr() string {
	return `CASE WHEN LOWER(action) = 'blocked'
		OR LOWER(action) = 'verification failed'
		THEN 1 ELSE 0 END`
}

// browserAISensitiveCaseExpr matches real predicted_category values written by PredictAndLog
// (CONFIDENTIAL_DATA_REDACTED, UNSCANNED_FILE, …) plus legacy LEAK/SECRET/PII labels.
func browserAISensitiveCaseExpr() string {
	return `CASE WHEN UPPER(COALESCE(predicted_category, '')) LIKE 'CONFIDENTIAL%'
		OR UPPER(COALESCE(predicted_category, '')) LIKE 'UNSCANNED%'
		OR UPPER(COALESCE(predicted_category, '')) LIKE 'FILE_VERIFICATION%'
		OR UPPER(COALESCE(predicted_category, '')) LIKE '%PII%'
		OR UPPER(COALESCE(predicted_category, '')) LIKE '%LEAK%'
		OR UPPER(COALESCE(predicted_category, '')) LIKE '%SECRET%'
		OR UPPER(COALESCE(predicted_category, '')) LIKE '%EXPOSURE%'
		THEN 1 ELSE 0 END`
}

func browserAILeakCaseExpr() string {
	// Leak / exposure signal: sensitive categories OR elevated risk OR enforcement action.
	return `CASE WHEN UPPER(COALESCE(predicted_category, '')) LIKE 'CONFIDENTIAL%'
		OR UPPER(COALESCE(predicted_category, '')) LIKE 'UNSCANNED%'
		OR UPPER(COALESCE(predicted_category, '')) LIKE 'FILE_VERIFICATION%'
		OR UPPER(COALESCE(predicted_category, '')) LIKE '%LEAK%'
		OR UPPER(COALESCE(predicted_category, '')) LIKE '%SECRET%'
		OR UPPER(COALESCE(predicted_category, '')) LIKE '%EXPOSURE%'
		OR UPPER(COALESCE(predicted_category, '')) LIKE '%PII%'
		OR COALESCE(risk_score, 0) >= 70
		OR UPPER(COALESCE(predictive_risk, '')) IN ('HIGH', 'CRITICAL')
		OR LOWER(action) IN ('blocked', 'redacted', 'warned')
		OR LOWER(action) = 'verification failed'
		THEN 1 ELSE 0 END`
}

func browserAIRedactCaseExpr() string {
	return `CASE WHEN LOWER(action) IN ('redacted', 'redact')
		OR (LOWER(action) = 'allowed' AND (UPPER(user_prompt_full) LIKE '%[REDACTED]%' OR UPPER(user_prompt_preview) LIKE '%[REDACTED]%'))
		THEN 1 ELSE 0 END`
}

// browserAIAllowedCaseExpr: Allowed rows that were not client-masked (those count as Redacted).
func browserAIAllowedCaseExpr() string {
	return `CASE WHEN LOWER(action) = 'allowed'
		AND NOT (UPPER(COALESCE(user_prompt_full, '')) LIKE '%[REDACTED]%' OR UPPER(COALESCE(user_prompt_preview, '')) LIKE '%[REDACTED]%')
		THEN 1 ELSE 0 END`
}

func browserAIWarnedCaseExpr() string {
	return `CASE WHEN LOWER(action) IN ('warned', 'warn') THEN 1 ELSE 0 END`
}

// ExtensionConnectedWindow: an extension counts as connected only if it reported recently.
const ExtensionConnectedWindow = 5 * time.Minute

func browserAIJSONTextExpr(dialect, column, key string) string {
	switch dbdialect.NormalizeDialect(dialect) {
	case "sqlite":
		return fmt.Sprintf("json_extract(%s, '$.%s')", column, key)
	case "mysql":
		return fmt.Sprintf("JSON_UNQUOTE(JSON_EXTRACT(%s, '$.%s'))", column, key)
	case "sqlserver":
		return fmt.Sprintf("JSON_VALUE(%s, '$.%s')", column, key)
	case "oracle":
		return fmt.Sprintf("JSON_VALUE(%s, '$.%s')", column, key)
	default:
		// PostgreSQL — metadata is text; only cast when it looks like a JSON object.
		return fmt.Sprintf(
			"NULLIF(TRIM(CASE WHEN %s ~ '^\\s*\\{' THEN (%s)::json ->> '%s' ELSE NULL END), '')",
			column, column, key,
		)
	}
}

func browserAIMonitorLabelExpr(dialect string) string {
	mon := browserAIJSONTextExpr(dialect, "metadata", "monitor")
	src := browserAIJSONTextExpr(dialect, "metadata", "source")
	ua := browserAIJSONTextExpr(dialect, "metadata", "user_agent")
	return fmt.Sprintf(`CASE
		WHEN LOWER(COALESCE(%s, '')) IN ('app', 'desktop', 'desktop_app', 'exe', 'agent') THEN 'App'
		WHEN LOWER(COALESCE(%s, '')) IN ('desktop_app', 'app', 'desktop', 'exe', 'agent') THEN 'App'
		WHEN LOWER(COALESCE(%s, '')) LIKE '%%electron%%'
			OR LOWER(COALESCE(%s, '')) LIKE '%%chatgpt/%%'
			OR LOWER(COALESCE(%s, '')) LIKE '%%claude/%%'
			OR LOWER(COALESCE(%s, '')) LIKE '%%perplexity/%%'
			OR LOWER(COALESCE(%s, '')) LIKE '%%deepseek/%%'
		THEN 'App'
		ELSE 'Browser'
	END`, mon, src, ua, ua, ua, ua, ua)
}

func browserAIChannelLabelExpr(dialect string) string {
	expr := `CASE
		WHEN LOWER(COALESCE(predicted_category, '')) LIKE '%clipboard%'
			OR UPPER(COALESCE(user_prompt_preview, '')) LIKE '%[CLIPBOARD%'
			OR LOWER(COALESCE(user_prompt_preview, '')) LIKE '%--copy paste%'
			OR LOWER(COALESCE(user_prompt_full, '')) LIKE '%--copy paste%'
		THEN 'Clipboard'
		WHEN LOWER(COALESCE(predicted_category, '')) LIKE '%drag%'
			OR LOWER(COALESCE(user_prompt_preview, '')) LIKE '%drag%drop%'
			OR LOWER(COALESCE(user_prompt_full, '')) LIKE '%drag%drop%'
		THEN 'Drag & drop'
		WHEN LOWER(COALESCE(predicted_category, '')) LIKE '%screenshot%'
			OR LOWER(COALESCE(user_prompt_preview, '')) LIKE '%screenshot%'
			OR LOWER(COALESCE(user_prompt_full, '')) LIKE '%screenshot%'
		THEN 'Screenshot'
		WHEN __ATTACHMENT_NON_EMPTY__
			OR UPPER(COALESCE(user_prompt_preview, '')) LIKE '[FILE UPLOAD]%'
			OR UPPER(COALESCE(user_prompt_full, '')) LIKE '[FILE UPLOAD]%'
		THEN 'File upload'
		WHEN UPPER(COALESCE(user_prompt_preview, '')) LIKE '[VOICE UPLOAD]%'
			OR UPPER(COALESCE(user_prompt_full, '')) LIKE '[VOICE UPLOAD]%'
			OR COALESCE(audio_duration_sec, 0) > 0
		THEN 'Voice'
		WHEN LOWER(COALESCE(predicted_category, '')) = 'site_block'
			OR UPPER(COALESCE(user_prompt_preview, '')) LIKE '%[SITE BLOCKED]%'
		THEN 'Site block'
		WHEN LOWER(COALESCE(predicted_category, '')) LIKE '%download%'
			OR LOWER(COALESCE(user_prompt_preview, '')) LIKE '%--download%'
			OR UPPER(COALESCE(user_prompt_preview, '')) LIKE '%[DOWNLOAD%'
		THEN 'Download'
		WHEN LOWER(COALESCE(predicted_category, '')) LIKE '%corporate%'
			OR LOWER(COALESCE(user_prompt_preview, '')) LIKE '%--corporate account%'
			OR UPPER(COALESCE(user_prompt_preview, '')) LIKE '%[UNAUTHORIZED DOMAIN]%'
		THEN 'Corporate'
		ELSE 'Prompt'
	END`
	// Oracle stores '' as NULL, so COALESCE(col,'') <> '' is never true there.
	return strings.ReplaceAll(expr, "__ATTACHMENT_NON_EMPTY__", dbdialect.NonEmptyColumn(dialect, "attachment_stored_name"))
}

// browserAIPostureScore is a single 0–100 glance metric for executives.
func browserAIPostureScore(d BrowserAIOverviewDashboard) int {
	score := 100.0
	score -= float64(d.AvgRisk) * 0.35
	if d.Total > 0 {
		score -= (float64(d.HighRisk) / float64(d.Total)) * 25
		score -= (float64(d.NeedsReview) / float64(d.Total)) * 20
		score -= (float64(d.SensitiveEvents) / float64(d.Total)) * 10
	}
	fleet := d.AgentsOnline + d.AgentsOffline
	if fleet > 0 {
		score -= (float64(d.AgentsOffline) / float64(fleet)) * 12
	}
	if d.AgentsTampered > 0 {
		pen := float64(d.AgentsTampered) * 4
		if pen > 15 {
			pen = 15
		}
		score -= pen
	}
	if score < 0 {
		score = 0
	}
	if score > 100 {
		score = 100
	}
	return int(score + 0.5)
}

// enrichOverviewUserRanks fills username / email / hostname from Guard agents.
func enrichOverviewUserRanks(ctx context.Context, db *gorm.DB, ranks []BrowserAIUserRank) {
	if db == nil || len(ranks) == 0 {
		return
	}
	ids := make([]string, 0, len(ranks))
	hosts := make([]string, 0, len(ranks))
	for _, r := range ranks {
		if id := strings.TrimSpace(r.AgentID); id != "" {
			ids = append(ids, id)
		}
		if h := strings.TrimSpace(r.Hostname); h != "" {
			hosts = append(hosts, h)
		}
		// Label itself may be an agent id / hostname when logs lack AD fields.
		if l := strings.TrimSpace(r.Label); l != "" {
			if strings.Contains(l, "-") && !strings.Contains(l, "@") && !strings.Contains(l, "\\") {
				ids = append(ids, l)
			} else {
				hosts = append(hosts, l)
			}
		}
	}
	idents := agentIdentityByID(ctx, db, ids, hosts)

	// Also load hostname from agents for display.
	type agentLite struct {
		ID           string
		Hostname     string
		Username     string
		ContactEmail string
		ADUpn        string
		ADDomain     string
	}
	byID := map[string]agentLite{}
	byHost := map[string]agentLite{}
	addAgents := func(rows []agentLite) {
		for _, a := range rows {
			byID[a.ID] = a
			if h := strings.ToLower(strings.TrimSpace(a.Hostname)); h != "" {
				byHost[h] = a
			}
		}
	}
	if len(ids) > 0 {
		var agents []agentLite
		_ = db.WithContext(ctx).Model(&BrowserAIAgent{}).
			Select("id", "hostname", "username", "contact_email", "ad_upn", "ad_domain").
			Where("id IN ?", ids).
			Find(&agents).Error
		addAgents(agents)
	}
	if hostKeys := lowerTrimmed(hosts); len(hostKeys) > 0 {
		var more []agentLite
		_ = db.WithContext(ctx).Model(&BrowserAIAgent{}).
			Select("id", "hostname", "username", "contact_email", "ad_upn", "ad_domain").
			Where("LOWER(hostname) IN ?", hostKeys).
			Find(&more).Error
		addAgents(more)
	}

	for i := range ranks {
		r := &ranks[i]
		ag, ok := byID[strings.TrimSpace(r.AgentID)]
		if !ok {
			ag, ok = byHost[strings.ToLower(strings.TrimSpace(r.Hostname))]
		}
		if !ok {
			ag, ok = byHost[strings.ToLower(strings.TrimSpace(r.Label))]
		}
		if !ok {
			ag, ok = byID[strings.TrimSpace(r.Label)]
		}
		if ok {
			full := BrowserAIAgent{
				ID: ag.ID, Hostname: ag.Hostname, Username: ag.Username,
				ContactEmail: ag.ContactEmail, ADUpn: ag.ADUpn, ADDomain: ag.ADDomain,
			}
			r.Username = AgentDisplayUser(full)
			r.Email = AgentDisplayEmail(full)
			if r.Hostname == "" {
				r.Hostname = strings.TrimSpace(ag.Hostname)
			}
			if r.AgentID == "" {
				r.AgentID = ag.ID
			}
		}
		ident := idents.lookup(r.AgentID, r.Hostname)
		if r.Email == "" {
			r.Email = strings.TrimSpace(ident.Email)
		}
		if r.Username == "" {
			r.Username = strings.TrimSpace(ident.User)
		}
		// Prefer username as primary label; keep prior label as hostname fallback.
		switch {
		case r.Username != "":
			r.Label = r.Username
		case r.Email != "":
			r.Label = r.Email
		case r.Hostname != "":
			r.Label = r.Hostname
		case strings.TrimSpace(r.Label) == "":
			r.Label = "Unknown"
		}
	}
}

func lowerTrimmed(vals []string) []string {
	out := make([]string, 0, len(vals))
	seen := map[string]struct{}{}
	for _, v := range vals {
		s := strings.ToLower(strings.TrimSpace(v))
		if s == "" {
			continue
		}
		if _, ok := seen[s]; ok {
			continue
		}
		seen[s] = struct{}{}
		out = append(out, s)
	}
	return out
}

// GetOverviewDashboard returns report-style aggregates for the Browser AI Overview tab.
// window: 24h | 7d | 30d | all (default all). platform: optional filter (empty = all).
// tzOffsetMin is the viewer's offset east of UTC in minutes (JS: -getTimezoneOffset()); Hourly uses it.
func (m *BrowserAIManager) GetOverviewDashboard(ctx context.Context, window, platform string, tzOffsetMin int) (BrowserAIOverviewDashboard, error) {
	out := BrowserAIOverviewDashboard{
		Window:     "all",
		Platforms:  []BrowserAINamedCount{},
		Categories: []BrowserAINamedCount{},
		Actions:    []BrowserAINamedCount{},
		RiskBands:  []BrowserAINamedCount{},
		Monitors:   []BrowserAIMonitorStat{},
		Channels:   []BrowserAINamedCount{},
		Domains:    []BrowserAINamedCount{},
		TopRules:   []BrowserAINamedCount{},
		TopUsers:   []BrowserAIUserRank{},
		TopLeakers: []BrowserAIUserRank{},
		Volume:     []BrowserAIVolumeBucket{},
		Hourly:     make([]BrowserAIHourlyBucket, 24),
	}
	for i := 0; i < 24; i++ {
		out.Hourly[i] = BrowserAIHourlyBucket{Hour: i}
	}

	db := m.GetDB()
	if db == nil {
		return out, fmt.Errorf("browser AI database is not connected")
	}

	window = strings.ToLower(strings.TrimSpace(window))
	platform = strings.ToLower(strings.TrimSpace(platform))
	if platform == "all" {
		platform = ""
	}
	out.Platform = platform

	now := time.Now()
	var since *time.Time
	bucketSecs := int64(86400)
	switch window {
	case "24h", "1d":
		t := now.Add(-24 * time.Hour)
		since = &t
		out.Window = "24h"
		bucketSecs = 3600
	case "7d":
		t := now.Add(-7 * 24 * time.Hour)
		since = &t
		out.Window = "7d"
		bucketSecs = 86400
	case "30d":
		t := now.Add(-30 * 24 * time.Hour)
		since = &t
		out.Window = "30d"
		bucketSecs = 86400
	default:
		out.Window = "all"
		bucketSecs = 86400
	}
	out.BucketSecs = bucketSecs

	base := func() *gorm.DB {
		q := db.WithContext(ctx).Model(&BrowserAILog{})
		if since != nil {
			q = q.Where("timestamp >= ?", *since)
		}
		if platform != "" {
			q = q.Where("LOWER(platform) = ?", platform)
		}
		return q
	}

	userKeyExpr := browserAIOverviewUserKeyExpr()
	userLabelExpr := browserAIOverviewUserLabelExpr()
	blockedExpr := browserAIBlockedCaseExpr()
	leakExpr := browserAILeakCaseExpr()
	sensitiveExpr := browserAISensitiveCaseExpr()
	redactExpr := browserAIRedactCaseExpr()
	allowedExpr := browserAIAllowedCaseExpr()
	warnedExpr := browserAIWarnedCaseExpr()
	highRiskExpr := browserAIHighRiskCaseExpr()
	kpiDialect := ""
	if db.Dialector != nil {
		kpiDialect = strings.ToLower(db.Dialector.Name())
	}
	attachExpr := dbdialect.NonEmptyColumn(kpiDialect, "attachment_stored_name")
	var kpi struct {
		Total          int64
		Blocked        int64
		Redacted       int64
		Warned         int64
		Allowed        int64
		HighRisk       int64
		AvgRisk        *float64
		TotalTokens    int64
		TotalCost      float64
		UniqueUsers    int64
		LeakEvents     int64
		NeedsReview    int64
		Sensitive      int64
		FileUploads    int64
		FileBlocked    int64
		// Aggregate MAX() loses the column type on SQLite (returns text), so scan raw
		// and normalize instead of scanning straight into *time.Time.
		LastActivityAt sql.NullString
	}
	if err := base().Select(fmt.Sprintf(`
		COUNT(*) AS total,
		COALESCE(SUM(%[1]s), 0) AS blocked,
		COALESCE(SUM(%[2]s), 0) AS redacted,
		COALESCE(SUM(%[3]s), 0) AS warned,
		COALESCE(SUM(%[4]s), 0) AS allowed,
		COALESCE(SUM(%[5]s), 0) AS high_risk,
		AVG(CASE WHEN risk_score > 0 THEN risk_score ELSE 10 END) AS avg_risk,
		COALESCE(SUM(CASE
			WHEN COALESCE(total_tokens, 0) > 0 THEN total_tokens
			WHEN COALESCE(prompt_tokens, 0) + COALESCE(completion_tokens, 0) > 0 THEN prompt_tokens + completion_tokens
			ELSE COALESCE(est_tokens, 0)
		END), 0) AS total_tokens,
		COALESCE(SUM(COALESCE(cost, 0)), 0) AS total_cost,
		COUNT(DISTINCT %[6]s) AS unique_users,
		COALESCE(SUM(%[7]s), 0) AS leak_events,
		COALESCE(SUM(CASE WHEN (%[5]s) = 1 AND LOWER(COALESCE(action, '')) = 'allowed' THEN 1 ELSE 0 END), 0) AS needs_review,
		COALESCE(SUM(%[8]s), 0) AS sensitive,
		COALESCE(SUM(CASE WHEN %[9]s
			OR UPPER(COALESCE(user_prompt_preview, '')) LIKE '[FILE UPLOAD]%%'
			OR UPPER(COALESCE(user_prompt_full, '')) LIKE '[FILE UPLOAD]%%'
			THEN 1 ELSE 0 END), 0) AS file_uploads,
		COALESCE(SUM(CASE WHEN (%[9]s
			OR UPPER(COALESCE(user_prompt_preview, '')) LIKE '[FILE UPLOAD]%%'
			OR UPPER(COALESCE(user_prompt_full, '')) LIKE '[FILE UPLOAD]%%')
			AND (%[1]s) = 1 THEN 1 ELSE 0 END), 0) AS file_blocked,
		MAX(timestamp) AS last_activity_at`, blockedExpr, redactExpr, warnedExpr, allowedExpr, highRiskExpr, userKeyExpr, leakExpr, sensitiveExpr, attachExpr)).Scan(&kpi).Error; err != nil {
		return out, err
	}
	out.Total = kpi.Total
	out.Blocked = kpi.Blocked
	out.Redacted = kpi.Redacted
	out.Warned = kpi.Warned
	out.Allowed = kpi.Allowed
	out.HighRisk = kpi.HighRisk
	out.TotalTokens = kpi.TotalTokens
	out.TotalCost = kpi.TotalCost
	out.UniqueUsers = kpi.UniqueUsers
	out.LeakEvents = kpi.LeakEvents
	out.NeedsReview = kpi.NeedsReview
	out.SensitiveEvents = kpi.Sensitive
	out.FileUploads = kpi.FileUploads
	out.FileBlocked = kpi.FileBlocked
	if raw := normalizeAggregateTimestamp(kpi.LastActivityAt.String); raw != "" {
		if ts, perr := time.Parse(time.RFC3339Nano, raw); perr == nil {
			out.LastActivityAt = &ts
		}
	}
	if kpi.AvgRisk != nil && kpi.Total > 0 {
		out.AvgRisk = int(*kpi.AvgRisk + 0.5)
	}

	// Prior equal-length window for trend deltas (clients always ask "vs last period?").
	if since != nil {
		duration := now.Sub(*since)
		if duration > 0 {
			prevUntil := *since
			prevSince := prevUntil.Add(-duration)
			prevQ := db.WithContext(ctx).Model(&BrowserAILog{}).
				Where("timestamp >= ? AND timestamp < ?", prevSince, prevUntil)
			if platform != "" {
				prevQ = prevQ.Where("LOWER(platform) = ?", platform)
			}
			var prev struct {
				Total    int64
				Blocked  int64
				HighRisk int64
				AvgRisk  *float64
			}
			_ = prevQ.Select(fmt.Sprintf(`
				COUNT(*) AS total,
				COALESCE(SUM(%s), 0) AS blocked,
				COALESCE(SUM(%s), 0) AS high_risk,
				AVG(CASE WHEN risk_score > 0 THEN risk_score ELSE 10 END) AS avg_risk`, blockedExpr, highRiskExpr)).Scan(&prev).Error
			out.HasPriorPeriod = true
			out.PrevTotal = prev.Total
			out.PrevBlocked = prev.Blocked
			out.PrevHighRisk = prev.HighRisk
			if prev.AvgRisk != nil && prev.Total > 0 {
				out.PrevAvgRisk = int(*prev.AvgRisk + 0.5)
			}
		}
	}

	// Fleet status (independent of prompt window/platform).
	active, uninstalled, paused, offline, _ := m.CountAgentsStatus(ctx, "")
	out.AgentsOnline = active
	out.AgentsOffline = offline
	out.AgentsPaused = paused
	out.AgentsUninstalled = uninstalled
	_ = db.WithContext(ctx).Model(&BrowserAIAgent{}).
		Where("LOWER(health_status) = ?", "tampered").
		Count(&out.AgentsTampered).Error
	_ = db.WithContext(ctx).Model(&BrowserAIAgent{}).
		Where("uninstall_requested = ? OR LOWER(status) IN (?, ?)", true, AgentStatusUninstalled, "uninstall_pending").
		Count(&out.UninstallAttempts).Error
	_ = db.WithContext(ctx).Model(&BrowserAIAgent{}).
		Where("LOWER(extension_status) = ? AND LOWER(status) = ? AND extension_last_seen_at >= ?",
			"connected", AgentStatusActive, now.Add(-ExtensionConnectedWindow)).
		Count(&out.ExtensionsConnected).Error

	// Executive posture score 0–100 (what CISOs glance first).
	out.PostureScore = browserAIPostureScore(out)

	type namedRow struct {
		Name  string
		Count int64
	}

	var platformRows []namedRow
	_ = base().Select(`LOWER(COALESCE(NULLIF(TRIM(platform), ''), 'unknown')) AS name, COUNT(*) AS count`).
		Group("LOWER(COALESCE(NULLIF(TRIM(platform), ''), 'unknown'))").
		Order("count DESC").
		Limit(12).
		Scan(&platformRows).Error
	for _, r := range platformRows {
		out.Platforms = append(out.Platforms, BrowserAINamedCount{Name: r.Name, Count: r.Count})
	}

	var categoryRows []namedRow
	_ = base().Select(`UPPER(COALESCE(NULLIF(TRIM(predicted_category), ''), 'SAFE')) AS name, COUNT(*) AS count`).
		Group("UPPER(COALESCE(NULLIF(TRIM(predicted_category), ''), 'SAFE'))").
		Order("count DESC").
		Limit(12).
		Scan(&categoryRows).Error
	for _, r := range categoryRows {
		out.Categories = append(out.Categories, BrowserAINamedCount{Name: r.Name, Count: r.Count})
	}

	var actionRows []namedRow
	_ = base().Select(`LOWER(COALESCE(NULLIF(TRIM(action), ''), 'allowed')) AS name, COUNT(*) AS count`).
		Group("LOWER(COALESCE(NULLIF(TRIM(action), ''), 'allowed'))").
		Order("count DESC").
		Limit(12).
		Scan(&actionRows).Error
	for _, r := range actionRows {
		out.Actions = append(out.Actions, BrowserAINamedCount{Name: r.Name, Count: r.Count})
	}

	// Risk bands from risk_score / predictive_risk — independent of Allowed vs Blocked.
	type riskBandRow struct {
		Low      int64
		Medium   int64
		High     int64
		Critical int64
	}
	var bands riskBandRow
	_ = base().Select(`
		COALESCE(SUM(CASE
			WHEN UPPER(COALESCE(predictive_risk, '')) = 'CRITICAL' OR COALESCE(risk_score, 0) >= 90 THEN 1 ELSE 0
		END), 0) AS critical,
		COALESCE(SUM(CASE
			WHEN (UPPER(COALESCE(predictive_risk, '')) = 'HIGH' OR COALESCE(risk_score, 0) >= 70)
				AND NOT (UPPER(COALESCE(predictive_risk, '')) = 'CRITICAL' OR COALESCE(risk_score, 0) >= 90)
			THEN 1 ELSE 0
		END), 0) AS high,
		COALESCE(SUM(CASE
			WHEN (UPPER(COALESCE(predictive_risk, '')) = 'MEDIUM' OR (COALESCE(risk_score, 0) >= 40 AND COALESCE(risk_score, 0) < 70))
				AND UPPER(COALESCE(predictive_risk, '')) NOT IN ('HIGH', 'CRITICAL')
			THEN 1 ELSE 0
		END), 0) AS medium,
		COALESCE(SUM(CASE
			WHEN COALESCE(risk_score, 0) < 40
				AND UPPER(COALESCE(predictive_risk, '')) NOT IN ('MEDIUM', 'HIGH', 'CRITICAL')
			THEN 1 ELSE 0
		END), 0) AS low`).Scan(&bands).Error
	out.RiskBands = []BrowserAINamedCount{
		{Name: "Low", Count: bands.Low},
		{Name: "Medium", Count: bands.Medium},
		{Name: "High", Count: bands.High},
		{Name: "Critical", Count: bands.Critical},
	}

	dialectName := ""
	if db.Dialector != nil {
		dialectName = strings.ToLower(db.Dialector.Name())
	}
	monitorExpr := browserAIMonitorLabelExpr(dialectName)
	channelExpr := browserAIChannelLabelExpr(dialectName)

	type monitorRow struct {
		Name     string
		Prompts  int64
		Blocked  int64
		Redacted int64
		HighRisk int64
		Tokens   int64
		AvgRisk  *float64
	}
	var monitorRows []monitorRow
	_ = base().Select(fmt.Sprintf(`%s AS name,
		COUNT(*) AS prompts,
		COALESCE(SUM(%s), 0) AS blocked,
		COALESCE(SUM(%s), 0) AS redacted,
		COALESCE(SUM(%s), 0) AS high_risk,
		COALESCE(SUM(CASE
			WHEN COALESCE(total_tokens, 0) > 0 THEN total_tokens
			WHEN COALESCE(prompt_tokens, 0) + COALESCE(completion_tokens, 0) > 0 THEN prompt_tokens + completion_tokens
			ELSE COALESCE(est_tokens, 0)
		END), 0) AS tokens,
		AVG(CASE WHEN risk_score > 0 THEN risk_score ELSE 10 END) AS avg_risk`, monitorExpr, blockedExpr, redactExpr, highRiskExpr)).
		Group(monitorExpr).
		Order("prompts DESC").
		Scan(&monitorRows).Error
	for _, r := range monitorRows {
		avg := 0
		if r.AvgRisk != nil {
			avg = int(*r.AvgRisk + 0.5)
		}
		out.Monitors = append(out.Monitors, BrowserAIMonitorStat{
			Name: r.Name, Prompts: r.Prompts, Blocked: r.Blocked, Redacted: r.Redacted,
			HighRisk: r.HighRisk, Tokens: r.Tokens, AvgRisk: avg,
		})
	}
	// Ensure both Browser and App appear even when one side is empty.
	haveMon := map[string]bool{}
	for _, m := range out.Monitors {
		haveMon[m.Name] = true
	}
	for _, name := range []string{"Browser", "App"} {
		if !haveMon[name] {
			out.Monitors = append(out.Monitors, BrowserAIMonitorStat{Name: name})
		}
	}

	var channelRows []namedRow
	_ = base().Select(fmt.Sprintf(`%s AS name, COUNT(*) AS count`, channelExpr)).
		Group(channelExpr).
		Order("count DESC").
		Scan(&channelRows).Error
	for _, r := range channelRows {
		out.Channels = append(out.Channels, BrowserAINamedCount{Name: r.Name, Count: r.Count})
	}

	var domainRows []namedRow
	_ = base().Select(`LOWER(COALESCE(NULLIF(TRIM(domain), ''), NULLIF(TRIM(platform), ''), 'unknown')) AS name, COUNT(*) AS count`).
		Group("LOWER(COALESCE(NULLIF(TRIM(domain), ''), NULLIF(TRIM(platform), ''), 'unknown'))").
		Order("count DESC").
		Limit(8).
		Scan(&domainRows).Error
	for _, r := range domainRows {
		out.Domains = append(out.Domains, BrowserAINamedCount{Name: r.Name, Count: r.Count})
	}

	var ruleRows []namedRow
	_ = base().Select(`COALESCE(NULLIF(TRIM(rule_triggered), ''), '(no rule)') AS name, COUNT(*) AS count`).
		Where("NULLIF(TRIM(rule_triggered), '') IS NOT NULL").
		Group("COALESCE(NULLIF(TRIM(rule_triggered), ''), '(no rule)')").
		Order("count DESC").
		Limit(8).
		Scan(&ruleRows).Error
	for _, r := range ruleRows {
		out.TopRules = append(out.TopRules, BrowserAINamedCount{Name: r.Name, Count: r.Count})
	}

	type userRow struct {
		UserKey  string
		Label    string
		AgentID  string
		Hostname string
		Prompts  int64
		Tokens   int64
		Blocked  int64
		Redacted int64
		Leaks    int64
		HighRisk int64
		AvgRisk  *float64
		MaxRisk  int
	}
	userSelect := fmt.Sprintf(`%s AS user_key,
		MAX(%s) AS label,
		MAX(NULLIF(TRIM(agent_id), '')) AS agent_id,
		MAX(NULLIF(TRIM(agent_hostname), '')) AS hostname,
		COUNT(*) AS prompts,
		COALESCE(SUM(CASE
			WHEN COALESCE(total_tokens, 0) > 0 THEN total_tokens
			WHEN COALESCE(prompt_tokens, 0) + COALESCE(completion_tokens, 0) > 0 THEN prompt_tokens + completion_tokens
			ELSE COALESCE(est_tokens, 0)
		END), 0) AS tokens,
		COALESCE(SUM(%s), 0) AS blocked,
		COALESCE(SUM(%s), 0) AS redacted,
		COALESCE(SUM(%s), 0) AS leaks,
		COALESCE(SUM(%s), 0) AS high_risk,
		AVG(CASE WHEN risk_score > 0 THEN risk_score ELSE 10 END) AS avg_risk,
		COALESCE(MAX(risk_score), 0) AS max_risk`, userKeyExpr, userLabelExpr, blockedExpr, redactExpr, leakExpr, highRiskExpr)

	toRank := func(r userRow) BrowserAIUserRank {
		avg := 0
		if r.AvgRisk != nil {
			avg = int(*r.AvgRisk + 0.5)
		}
		return BrowserAIUserRank{
			Label:    strings.TrimSpace(r.Label),
			AgentID:  strings.TrimSpace(r.AgentID),
			Hostname: strings.TrimSpace(r.Hostname),
			Prompts:  r.Prompts,
			Tokens:   r.Tokens,
			Blocked:  r.Blocked,
			Redacted: r.Redacted,
			Leaks:    r.Leaks,
			HighRisk: r.HighRisk,
			AvgRisk:  avg,
			MaxRisk:  r.MaxRisk,
		}
	}

	var topUsers []userRow
	_ = base().Select(userSelect).
		Group(userKeyExpr).
		Order("prompts DESC").
		Limit(10).
		Scan(&topUsers).Error
	for _, r := range topUsers {
		out.TopUsers = append(out.TopUsers, toRank(r))
	}

	// Highest risk users — ranked by risk score (includes Allowed / monitor-only).
	var topRisk []userRow
	_ = base().Select(userSelect).
		Group(userKeyExpr).
		Having(fmt.Sprintf("AVG(CASE WHEN risk_score > 0 THEN risk_score ELSE 10 END) >= 20 OR SUM(%s) > 0 OR SUM(%s) > 0", highRiskExpr, leakExpr)).
		Order("avg_risk DESC, high_risk DESC, leaks DESC").
		Limit(10).
		Scan(&topRisk).Error
	for _, r := range topRisk {
		out.TopLeakers = append(out.TopLeakers, toRank(r))
	}

	enrichOverviewUserRanks(ctx, db, out.TopUsers)
	enrichOverviewUserRanks(ctx, db, out.TopLeakers)

	dialect := ""
	if db.Dialector != nil {
		dialect = strings.ToLower(db.Dialector.Name())
	}
	bucketExpr := histogramBucketTimestampExpr(dialect, bucketSecs)
	type volRow struct {
		Bucket   int64
		Total    int64
		Blocked  int64
		Redacted int64
		Allowed  int64
	}
	var volRows []volRow
	_ = base().Select(fmt.Sprintf(`%s AS bucket,
		COUNT(*) AS total,
		COALESCE(SUM(%s), 0) AS blocked,
		COALESCE(SUM(%s), 0) AS redacted,
		COALESCE(SUM(%s), 0) AS allowed`, bucketExpr, blockedExpr, redactExpr, allowedExpr)).
		Group("bucket").
		Order("bucket ASC").
		Scan(&volRows).Error
	for _, r := range volRows {
		out.Volume = append(out.Volume, BrowserAIVolumeBucket{
			Timestamp: time.Unix(r.Bucket, 0).UTC(),
			Total:     r.Total,
			Blocked:   r.Blocked,
			Redacted:  r.Redacted,
			Allowed:   r.Allowed,
		})
	}

	// Hour-of-day in the viewer's timezone: 15-minute UTC epoch buckets shifted by the
	// offset (handles +5:30 / +5:45 zones; DB session timezone never matters).
	if tzOffsetMin < -14*60 || tzOffsetMin > 14*60 {
		tzOffsetMin = 0
	}
	quarterExpr := histogramBucketTimestampExpr(dialect, 900)
	type quarterRow struct {
		Bucket int64
		Count  int64
	}
	var quarterRows []quarterRow
	_ = base().Select(fmt.Sprintf("%s AS bucket, COUNT(*) AS count", quarterExpr)).
		Group("bucket").
		Scan(&quarterRows).Error
	for _, r := range quarterRows {
		local := r.Bucket + int64(tzOffsetMin)*60
		hour := int(((local % 86400) + 86400) % 86400 / 3600)
		out.Hourly[hour].Count += r.Count
	}

	return out, nil
}

func (m *BrowserAIManager) ClearLogs(ctx context.Context) error {
	return m.ClearLogsInRange(ctx, nil, nil)
}

// ClearLogsInRange deletes prompt logs. If both since and until are nil, clears all.
// Otherwise deletes rows where timestamp >= since (if set) AND timestamp < until (if set).
func (m *BrowserAIManager) ClearLogsInRange(ctx context.Context, since, until *time.Time) error {
	db := m.GetDB()
	if db == nil {
		return nil
	}
	q := db.WithContext(ctx)
	if since == nil && until == nil {
		err := q.Exec("DELETE FROM browser_ai_logs").Error
		m.invalidateLogsPage()
		return err
	}
	query := q.Model(&BrowserAILog{})
	if since != nil {
		query = query.Where("timestamp >= ?", *since)
	}
	if until != nil {
		query = query.Where("timestamp < ?", *until)
	}
	err := query.Delete(&BrowserAILog{}).Error
	m.invalidateLogsPage()
	return err
}

func (m *BrowserAIManager) RecordSearchLog(ctx context.Context, entry *BrowserAISearchLog) error {
	db := m.GetDB()
	if db == nil || entry == nil {
		return nil
	}
	if entry.ID == "" {
		entry.ID = uuid.New().String()
	}
	if entry.Timestamp.IsZero() {
		entry.Timestamp = time.Now()
	}
	if entry.CreatedAt.IsZero() {
		entry.CreatedAt = entry.Timestamp
	}
	if entry.Engine == "" {
		entry.Engine = "Google"
	}
	if entry.Browser == "" {
		entry.Browser = "Unknown"
	}
	if entry.PredictiveRisk == "" {
		entry.PredictiveRisk = "LOW"
	}
	if entry.RiskCategory == "" {
		entry.RiskCategory = "General Search"
	}
	entry.Query = SanitizeDBString(entry.Query)
	entry.ClickedURL = SanitizeDBString(entry.ClickedURL)
	entry.ClickedTitle = SanitizeDBString(entry.ClickedTitle)
	entry.URL = SanitizeDBString(entry.URL)
	entry.Host = SanitizeDBString(entry.Host)
	entry.ClientIP = SanitizeDBString(entry.ClientIP)
	entry.AgentHostname = SanitizeDBString(entry.AgentHostname)
	entry.AgentID = SanitizeDBString(entry.AgentID)
	entry.Engine = SanitizeDBString(entry.Engine)
	entry.Browser = SanitizeDBString(entry.Browser)
	entry.RiskCategory = SanitizeDBString(entry.RiskCategory)
	entry.PredictiveRisk = SanitizeDBString(entry.PredictiveRisk)

	// Attach clicked result link to the matching parent query row only.
	// Never fall back to "latest search" when Query is empty — that mis-attributes
	// clicks from an older SERP tab onto whichever search happened last.
	if entry.ClickedURL != "" {
		cleanQ := strings.ToLower(strings.TrimSpace(entry.Query))
		if cleanQ != "" {
			var parent BrowserAISearchLog
			cutoff := time.Now().Add(-10 * time.Minute)
			q := db.WithContext(ctx).Model(&BrowserAISearchLog{}).Where("created_at >= ?", cutoff)
			if entry.ClientIP != "" && entry.ClientIP != "127.0.0.1" {
				if entry.AgentHostname != "" {
					q = q.Where("(client_ip = ? OR agent_hostname = ?)", entry.ClientIP, entry.AgentHostname)
				} else {
					q = q.Where("client_ip = ?", entry.ClientIP)
				}
			} else if entry.AgentHostname != "" {
				q = q.Where("agent_hostname = ?", entry.AgentHostname)
			}
			dial := db.Dialector.Name()
			q = q.Where(dbdialect.LowerTextEqualsCondition(dial, "query"), cleanQ)
			if err := q.Order("created_at DESC").First(&parent).Error; err == nil && parent.ID != "" {
				parent.ClickedURL = entry.ClickedURL
				parent.ClickedTitle = entry.ClickedTitle
				if entry.IsIncognito {
					parent.IsIncognito = true
				}
				if entry.RiskScore > parent.RiskScore {
					parent.RiskScore = entry.RiskScore
					parent.PredictiveRisk = entry.PredictiveRisk
					parent.RiskCategory = entry.RiskCategory
				}
				return db.WithContext(ctx).Save(&parent).Error
			}
		}
	}

	if err := db.WithContext(ctx).Create(entry).Error; err != nil {
		log.Printf("[BrowserAI] Database create failed for search log: %v — attempting auto-migrate and retry", err)
		_ = db.WithContext(ctx).AutoMigrate(&BrowserAISearchLog{})
		entry.ClickedTitle = SafePromptPreview(entry.ClickedTitle, 200)
		entry.Query = SafePromptPreview(entry.Query, 500)
		if retryErr := db.WithContext(ctx).Create(entry).Error; retryErr == nil {
			return nil
		}
		return err
	}
	return nil
}

func (m *BrowserAIManager) GetSearchLogs(ctx context.Context, engine, browser, isIncognito, search string, limit, offset int) ([]BrowserAISearchLog, int64, int64, int64, int64, error) {
	var logs []BrowserAISearchLog
	var total int64
	var incognitoCount int64
	var queriesCount int64
	var clicksCount int64

	db := m.GetDB()
	if db == nil {
		return nil, 0, 0, 0, 0, fmt.Errorf("browser AI database is not connected")
	}

	query := db.WithContext(ctx).Model(&BrowserAISearchLog{})

	if engine != "" && strings.ToLower(engine) != "all" {
		query = query.Where("LOWER(engine) LIKE ?", "%"+strings.ToLower(engine)+"%")
	}
	if browser != "" && strings.ToLower(browser) != "all" {
		query = query.Where("LOWER(browser) LIKE ?", "%"+strings.ToLower(browser)+"%")
	}
	if isIncognito == "true" {
		query = query.Where("is_incognito = ?", true)
	} else if isIncognito == "false" {
		query = query.Where("is_incognito = ?", false)
	}
	if search != "" {
		s := "%" + strings.ToLower(search) + "%"
		query = query.Where(
			lowerCol(db, "query")+" LIKE ? OR "+lowerCol(db, "clicked_url")+" LIKE ? OR "+lowerCol(db, "clicked_title")+" LIKE ? OR LOWER(agent_hostname) LIKE ? OR LOWER(client_ip) LIKE ? OR LOWER(browser) LIKE ? OR LOWER(engine) LIKE ? OR agent_id IN (?)",
			s, s, s, s, s, s, s, agentIDsMatchingIdentity(ctx, db, s),
		)
	}

	if err := query.Session(&gorm.Session{}).Count(&total).Error; err != nil {
		return nil, 0, 0, 0, 0, err
	}
	// KPI cards follow the active filters (same WHERE as the table).
	_ = query.Session(&gorm.Session{}).Where("is_incognito = ?", true).Count(&incognitoCount).Error
	_ = query.Session(&gorm.Session{}).Where(dbdialect.NonEmptyColumn(dialName(db), "query")).Count(&queriesCount).Error
	_ = query.Session(&gorm.Session{}).Where(dbdialect.NonEmptyColumn(dialName(db), "clicked_url")).Count(&clicksCount).Error

	if limit <= 0 {
		limit = 50
	}
	if offset < 0 {
		offset = 0
	}

	err := query.Session(&gorm.Session{}).Order("timestamp DESC").Limit(limit).Offset(offset).Find(&logs).Error
	if err != nil {
		return nil, 0, 0, 0, 0, err
	}
	if logs == nil {
		logs = []BrowserAISearchLog{}
	}
	ids := make([]string, 0, len(logs))
	hosts := make([]string, 0, len(logs))
	for i := range logs {
		ids = append(ids, logs[i].AgentID)
		hosts = append(hosts, logs[i].AgentHostname)
	}
	idents := agentIdentityByID(ctx, db, ids, hosts)
	for i := range logs {
		ident := idents.lookup(logs[i].AgentID, logs[i].AgentHostname)
		logs[i].UserEmail = ident.Email
		logs[i].AgentUser = ident.User
	}
	return logs, total, incognitoCount, queriesCount, clicksCount, nil
}

// AgentDisplayEmail picks the same address the Guard Agents "Email" column shows:
// contact email, then AD UPN, then username — only when it looks like an email.
func AgentDisplayEmail(a BrowserAIAgent) string {
	for _, v := range []string{a.ContactEmail, a.ADUpn, a.Username} {
		v = strings.TrimSpace(v)
		if strings.Contains(v, "@") {
			return v
		}
	}
	return ""
}

// AgentDisplayUser is the laptop user name: DOMAIN\user when domain-joined,
// else the local username, else the AD UPN.
func AgentDisplayUser(a BrowserAIAgent) string {
	user := strings.TrimSpace(a.Username)
	domain := strings.TrimSpace(a.ADDomain)
	switch {
	case user != "" && domain != "" && !strings.Contains(user, "\\"):
		return domain + "\\" + user
	case user != "":
		return user
	default:
		return strings.TrimSpace(a.ADUpn)
	}
}

type agentIdentity struct {
	Email string
	User  string
}

// agentIdentities resolves a log's Guard agent by ID first, then by hostname
// (some logs arrive with only the hostname, or an agent re-registered with a new ID).
type agentIdentities struct {
	byID   map[string]agentIdentity
	byHost map[string]agentIdentity
}

func (a agentIdentities) lookup(agentID, hostname string) agentIdentity {
	if v, ok := a.byID[strings.TrimSpace(agentID)]; ok && (v.Email != "" || v.User != "") {
		return v
	}
	return a.byHost[strings.ToLower(strings.TrimSpace(hostname))]
}

// agentIdentityByID loads display email and laptop user name for the agents behind a page of logs.
func agentIdentityByID(ctx context.Context, db *gorm.DB, ids, hosts []string) agentIdentities {
	out := agentIdentities{byID: map[string]agentIdentity{}, byHost: map[string]agentIdentity{}}
	if db == nil {
		return out
	}
	uniq := func(in []string, lower bool) []string {
		res := make([]string, 0, len(in))
		seen := map[string]bool{}
		for _, v := range in {
			v = strings.TrimSpace(v)
			if lower {
				v = strings.ToLower(v)
			}
			if v != "" && !seen[v] {
				seen[v] = true
				res = append(res, v)
			}
		}
		return res
	}
	idList := uniq(ids, false)
	hostList := uniq(hosts, true)
	if len(idList) == 0 && len(hostList) == 0 {
		return out
	}
	q := db.WithContext(ctx).Model(&BrowserAIAgent{}).
		Select("id", "hostname", "contact_email", "ad_upn", "ad_domain", "username", "last_seen_at")
	switch {
	case len(idList) > 0 && len(hostList) > 0:
		q = q.Where("id IN ? OR LOWER(hostname) IN ?", idList, hostList)
	case len(idList) > 0:
		q = q.Where("id IN ?", idList)
	default:
		q = q.Where("LOWER(hostname) IN ?", hostList)
	}
	var agents []BrowserAIAgent
	// Oldest first so the most recently seen agent wins for a shared hostname.
	if err := q.Order("last_seen_at ASC").Find(&agents).Error; err != nil {
		return out
	}
	for _, a := range agents {
		ident := agentIdentity{Email: AgentDisplayEmail(a), User: AgentDisplayUser(a)}
		out.byID[a.ID] = ident
		if h := strings.ToLower(strings.TrimSpace(a.Hostname)); h != "" && (ident.Email != "" || ident.User != "") {
			out.byHost[h] = ident
		}
	}
	return out
}

func (m *BrowserAIManager) cachedAgentIdentities(ctx context.Context, db *gorm.DB, ids, hosts []string) agentIdentities {
	m.mu.RLock()
	if time.Since(m.agentIdentAt) < 10*time.Second && m.agentIdentCache.byID != nil {
		hit := m.agentIdentCache
		m.mu.RUnlock()
		return hit
	}
	m.mu.RUnlock()
	idents := agentIdentityByID(ctx, db, ids, hosts)
	m.mu.Lock()
	m.agentIdentCache = idents
	m.agentIdentAt = time.Now()
	m.mu.Unlock()
	return idents
}

func (m *BrowserAIManager) storeLogsPage(key string, logs []BrowserAILog, total int64) {
	m.logsPageMu.Lock()
	m.logsPageKey = key
	m.logsPage = append([]BrowserAILog(nil), logs...)
	m.logsPageTotal = total
	m.logsPageGen = m.logsPageStamp
	m.logsPageReady = true
	m.logsPageMu.Unlock()
}

func (m *BrowserAIManager) invalidateLogsPage() {
	m.logsPageMu.Lock()
	m.logsPageStamp++
	m.logsPageReady = false
	m.logsPage = nil
	m.logsPageMu.Unlock()
	m.mu.Lock()
	m.logsCountAt = time.Time{}
	m.mu.Unlock()
}

func promptLogFitsCachedPage(row BrowserAILog, key string) bool {
	parts := strings.Split(key, "\x1f")
	if len(parts) != 8 {
		return false
	}
	agentID, hostname, platform, status, action, search := parts[0], parts[1], parts[2], parts[3], parts[4], parts[5]
	offset, _ := strconv.Atoi(parts[7])
	if offset != 0 || strings.TrimSpace(search) != "" {
		return false
	}
	if agentID != "" && row.AgentID != agentID {
		if !(row.AgentID == "" && hostname != "" && strings.EqualFold(row.AgentHostname, hostname)) {
			return false
		}
	} else if agentID == "" && hostname != "" && !strings.EqualFold(row.AgentHostname, hostname) {
		return false
	}
	if platform != "" && !strings.EqualFold(platform, "all") {
		if !strings.EqualFold(row.Platform, platform) && !strings.EqualFold(row.Domain, platform) {
			return false
		}
	}
	if status != "" && !strings.EqualFold(status, "all") {
		switch strings.ToLower(status) {
		case "blocked":
			if !strings.EqualFold(row.Action, "blocked") {
				return false
			}
		case "allowed":
			if !strings.EqualFold(row.Action, "allowed") {
				return false
			}
		default:
			if !strings.Contains(strings.ToLower(row.Status), strings.ToLower(status)) {
				return false
			}
		}
	}
	if action != "" && !strings.EqualFold(action, "all") {
		switch strings.ToLower(strings.TrimSpace(action)) {
		case "allowed":
			if !strings.EqualFold(row.Action, "allowed") || strings.Contains(strings.ToUpper(row.UserPromptFull), "[REDACTED]") {
				return false
			}
		case "redacted", "redact":
			if !strings.EqualFold(row.Action, "redacted") && !strings.EqualFold(row.Action, "redact") && !strings.Contains(strings.ToUpper(row.UserPromptFull), "[REDACTED]") {
				return false
			}
		case "siteblocked", "site_blocked", "site blocked":
			if !strings.Contains(strings.ToLower(row.UserPromptFull), "[site blocked]") && !strings.EqualFold(row.PredictedCategory, "site_block") {
				return false
			}
		default:
			if !strings.EqualFold(row.Action, action) {
				return false
			}
		}
	}
	return true
}

// publishPromptLogPage puts a just-written row on the cached first page so the
// next Prompt Logs poll returns it without another remote COUNT/Find.
func (m *BrowserAIManager) publishPromptLogPage(row BrowserAILog, created bool) {
	m.logsPageMu.Lock()
	defer m.logsPageMu.Unlock()
	if !m.logsPageReady || m.logsPageGen != m.logsPageStamp {
		// A Prompt Logs GET may still be reading the previous page. Drop that
		// snapshot so the next poll loads the row that was just written.
		m.logsPageStamp++
		m.logsPageReady = false
		return
	}
	if row.AgentUser == "" {
		row.AgentUser = strings.TrimSpace(row.DomainUser)
		if row.AgentUser == "" {
			row.AgentUser = strings.TrimSpace(row.ADUpn)
		}
	}
	if !promptLogFitsCachedPage(row, m.logsPageKey) {
		m.logsPageStamp++
		m.logsPageReady = false
		return
	}
	limit := 25
	if parts := strings.Split(m.logsPageKey, "\x1f"); len(parts) == 8 {
		if n, err := strconv.Atoi(parts[6]); err == nil && n > 0 {
			limit = n
		}
	}
	replaced := false
	for i := range m.logsPage {
		if m.logsPage[i].ID == row.ID {
			m.logsPage[i] = row
			replaced = true
			break
		}
	}
	if !replaced {
		m.logsPage = append([]BrowserAILog{row}, m.logsPage...)
		if len(m.logsPage) > limit {
			m.logsPage = m.logsPage[:limit]
		}
		if created {
			m.logsPageTotal++
		}
	}
}

func (m *BrowserAIManager) rememberRecentPromptLog(row BrowserAILog) {
	if row.ID == "" {
		return
	}
	cutoff := time.Now().Add(-16 * time.Minute)
	next := make([]BrowserAILog, 0, len(m.recentPromptLogs)+1)
	next = append(next, row)
	for _, prev := range m.recentPromptLogs {
		if prev.ID == row.ID {
			continue
		}
		if prev.CreatedAt.Before(cutoff) && prev.Timestamp.Before(cutoff) {
			continue
		}
		next = append(next, prev)
		if len(next) >= 240 {
			break
		}
	}
	m.recentPromptLogs = next
}

func (m *BrowserAIManager) rewindRecentPromptLogs(prompt string, d time.Duration) {
	m.promptPersistMu.Lock()
	defer m.promptPersistMu.Unlock()
	at := time.Now().Add(-d)
	for i := range m.recentPromptLogs {
		if m.recentPromptLogs[i].UserPromptFull == prompt {
			m.recentPromptLogs[i].CreatedAt = at
			m.recentPromptLogs[i].Timestamp = at
		}
	}
}

func (m *BrowserAIManager) recentPromptCandidates(agentID, hostname, clientIP string, window time.Duration) []BrowserAILog {
	cutoff := time.Now().Add(-window)
	out := make([]BrowserAILog, 0, len(m.recentPromptLogs))
	for _, row := range m.recentPromptLogs {
		if row.CreatedAt.Before(cutoff) && row.Timestamp.Before(cutoff) {
			continue
		}
		if hostname != "" {
			if row.AgentHostname != "" && row.AgentHostname != hostname {
				continue
			}
		} else if agentID != "" {
			if row.AgentID != "" && row.AgentID != agentID && row.ClientIP != clientIP && row.ClientIP != "127.0.0.1" && row.ClientIP != "::1" {
				continue
			}
		} else if clientIP != "" && row.ClientIP != "" && row.ClientIP != clientIP && row.ClientIP != "127.0.0.1" && row.ClientIP != "::1" {
			continue
		}
		out = append(out, row)
	}
	return out
}

// agentIDsMatchingIdentity returns agent IDs whose email / user name match a LIKE pattern
// (already lower-cased and %-wrapped), so log search finds rows by email or laptop user.
func agentIDsMatchingIdentity(ctx context.Context, db *gorm.DB, likePattern string) []string {
	ids := []string{}
	if db != nil {
		_ = db.WithContext(ctx).Model(&BrowserAIAgent{}).
			Where("LOWER(contact_email) LIKE ? OR LOWER(ad_upn) LIKE ? OR LOWER(username) LIKE ?", likePattern, likePattern, likePattern).
			Pluck("id", &ids).Error
	}
	if len(ids) == 0 {
		ids = []string{"__no_agent_match__"}
	}
	return ids
}

func (m *BrowserAIManager) ClearSearchLogs(ctx context.Context) error {
	return m.ClearSearchLogsInRange(ctx, nil, nil)
}

// ClearSearchLogsInRange deletes search logs. If both since and until are nil, clears all.
// Otherwise deletes rows where timestamp >= since (if set) AND timestamp < until (if set).
func (m *BrowserAIManager) ClearSearchLogsInRange(ctx context.Context, since, until *time.Time) error {
	db := m.GetDB()
	if db == nil {
		return nil
	}
	q := db.WithContext(ctx)
	if since == nil && until == nil {
		return q.Exec("DELETE FROM browser_ai_search_logs").Error
	}
	query := q.Model(&BrowserAISearchLog{})
	if since != nil {
		query = query.Where("timestamp >= ?", *since)
	}
	if until != nil {
		query = query.Where("timestamp < ?", *until)
	}
	return query.Delete(&BrowserAISearchLog{}).Error
}

// DeleteLogsByIDs deletes the given prompt log rows and returns how many were removed.
func (m *BrowserAIManager) DeleteLogsByIDs(ctx context.Context, ids []string) (int64, error) {
	db := m.GetDB()
	if db == nil || len(ids) == 0 {
		return 0, nil
	}
	res := db.WithContext(ctx).Where("id IN ?", ids).Delete(&BrowserAILog{})
	m.invalidateLogsPage()
	return res.RowsAffected, res.Error
}

// DeleteSearchLogsByIDs deletes the given search log rows and returns how many were removed.
func (m *BrowserAIManager) DeleteSearchLogsByIDs(ctx context.Context, ids []string) (int64, error) {
	db := m.GetDB()
	if db == nil || len(ids) == 0 {
		return 0, nil
	}
	res := db.WithContext(ctx).Where("id IN ?", ids).Delete(&BrowserAISearchLog{})
	return res.RowsAffected, res.Error
}

// ParseAttachmentRetentionDuration maps attachment retention ("10m", "1h", "2h", "1d", "7d") to time.Duration.
func ParseAttachmentRetentionDuration(retention string) time.Duration {
	switch strings.ToLower(strings.TrimSpace(retention)) {
	case "10m":
		return 10 * time.Minute
	case "1h":
		return 1 * time.Hour
	case "2h":
		return 2 * time.Hour
	case "1d":
		return 24 * time.Hour
	case "7d":
		return 7 * 24 * time.Hour
	default:
		return 1 * time.Hour
	}
}

func parseRetentionDuration(retention string) time.Duration {
	switch strings.ToLower(strings.TrimSpace(retention)) {
	case "1d":
		return 24 * time.Hour
	case "7d":
		return 7 * 24 * time.Hour
	case "30d":
		return 30 * 24 * time.Hour
	case "90d":
		return 90 * 24 * time.Hour
	case "180d":
		return 180 * 24 * time.Hour
	case "365d":
		return 365 * 24 * time.Hour
	default:
		return 7 * 24 * time.Hour
	}
}

// ApplySearchLogAutoDelete purges search logs older than the configured retention
// when search_log_auto_delete is enabled. Returns the cutoff used, or nil if disabled.
func (m *BrowserAIManager) ApplySearchLogAutoDelete(ctx context.Context) *time.Time {
	db := m.GetDB()
	if db == nil {
		return nil
	}
	var ctrl BrowserControlSettings
	if err := db.WithContext(ctx).Where("id = ?", BrowserControlSettingsID).First(&ctrl).Error; err != nil {
		return nil
	}
	if !ctrl.SearchLogAutoDelete {
		return nil
	}
	age := parseRetentionDuration(ctrl.SearchLogRetention)
	cutoff := time.Now().Add(-age)
	_ = db.WithContext(ctx).Where("timestamp < ?", cutoff).Delete(&BrowserAISearchLog{}).Error
	return &cutoff
}

// ApplyPromptLogAutoDelete purges prompt logs older than the configured retention
// when prompt_log_auto_delete is enabled. Returns the cutoff used, or nil if disabled.
func (m *BrowserAIManager) ApplyPromptLogAutoDelete(ctx context.Context) *time.Time {
	db := m.GetDB()
	if db == nil {
		return nil
	}
	var ctrl BrowserControlSettings
	if err := db.WithContext(ctx).Where("id = ?", BrowserControlSettingsID).First(&ctrl).Error; err != nil {
		return nil
	}
	if !ctrl.PromptLogAutoDelete {
		return nil
	}
	age := parseRetentionDuration(ctrl.PromptLogRetention)
	cutoff := time.Now().Add(-age)
	_ = db.WithContext(ctx).Where("timestamp < ?", cutoff).Delete(&BrowserAILog{}).Error
	m.invalidateLogsPage()
	return &cutoff
}

func (m *BrowserAIManager) cachedActiveRules(ctx context.Context) []BrowserGuardRule {
	m.mu.RLock()
	if m.activeRules != nil && time.Since(m.activeRulesAt) < 2*time.Second {
		out := m.activeRules
		m.mu.RUnlock()
		return out
	}
	m.mu.RUnlock()

	var rules []BrowserGuardRule
	db := m.GetDB()
	if db != nil {
		_ = db.WithContext(ctx).Where("active = ?", true).Find(&rules).Error
	}
	m.mu.Lock()
	m.activeRules = rules
	m.activeRulesAt = time.Now()
	m.mu.Unlock()
	return rules
}

func (m *BrowserAIManager) GetRules(ctx context.Context) ([]BrowserGuardRule, error) {
	var rules []BrowserGuardRule
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("browser AI database is not connected")
	}
	err := db.WithContext(ctx).Order("created_at ASC").Find(&rules).Error
	if err != nil {
		return rules, err
	}
	// Keep WARN as WARN (do not rewrite to REDACT). Normalize severity too.
	for i := range rules {
		rules[i].Action = NormalizeGuardRuleAction(rules[i].Action)
		rules[i].Severity = NormalizeGuardRuleSeverity(rules[i].Severity)
	}
	return rules, nil
}

func (m *BrowserAIManager) CreateRule(ctx context.Context, rule *BrowserGuardRule) error {
	db := m.GetDB()
	if db == nil {
		return fmt.Errorf("database not initialized")
	}
	m.ensureGovernanceScopeColumns(ctx)
	if rule.ID == "" {
		rule.ID = "rule-" + uuid.New().String()[:8]
	}
	rule.Name = strings.TrimSpace(rule.Name)
	if rule.RuleType == "" {
		rule.RuleType = "regex"
	}
	rule.RuleType = strings.TrimSpace(rule.RuleType)
	rule.BotProvider = strings.TrimSpace(rule.BotProvider)
	rule.BotModel = strings.TrimSpace(rule.BotModel)
	rule.BotPrompt = strings.TrimSpace(rule.BotPrompt)
	rule.BotReferenceImage = strings.TrimSpace(rule.BotReferenceImage)
	rule.BotReferenceImageType = strings.TrimSpace(rule.BotReferenceImageType)
	rule.Pattern = strings.TrimSpace(rule.Pattern)
	rule.Description = strings.TrimSpace(rule.Description)
	rule.WarningMessage = strings.TrimSpace(rule.WarningMessage)
	rule.Action = NormalizeGuardRuleAction(rule.Action)
	rule.Severity = NormalizeGuardRuleSeverity(rule.Severity)
	if err := ValidateGovernanceScope(rule.ScopeType, rule.ScopeID); err != nil {
		return err
	}
	rule.ScopeType, rule.ScopeID = NormalizeGovernanceScope(rule.ScopeType, rule.ScopeID)
	rule.ScopeLabel = strings.TrimSpace(rule.ScopeLabel)
	if rule.ScopeType == ScopeCommon {
		rule.ScopeLabel = "Common"
	} else if rule.ScopeLabel == "" {
		rule.ScopeLabel = rule.ScopeID
	}
	rule.CreatedAt = time.Now()
	return db.WithContext(ctx).Create(rule).Error
}

func (m *BrowserAIManager) UpdateRule(ctx context.Context, id string, updates map[string]any) error {
	db := m.GetDB()
	if db == nil {
		return fmt.Errorf("database not initialized")
	}
	allowed := map[string]bool{
		"name": true, "severity": true, "action": true, "pattern": true,
		"active": true, "description": true, "warning_message": true,
		"rule_type": true, "bot_provider": true, "bot_model": true, "bot_prompt": true,
		"bot_reference_image": true, "bot_reference_image_type": true,
		"scope_type": true, "scope_id": true, "scope_label": true,
	}
	filtered := make(map[string]any, len(updates))
	for k, v := range updates {
		if !allowed[k] {
			continue
		}
		if s, ok := v.(string); ok && (k == "name" || k == "pattern" || k == "description" || k == "warning_message" || k == "severity" || k == "action" || k == "rule_type" || k == "bot_provider" || k == "bot_model" || k == "bot_prompt" || k == "bot_reference_image" || k == "bot_reference_image_type" || k == "scope_type" || k == "scope_id" || k == "scope_label") {
			if k == "action" {
				filtered[k] = NormalizeGuardRuleAction(s)
			} else if k == "severity" {
				filtered[k] = NormalizeGuardRuleSeverity(s)
			} else {
				filtered[k] = strings.TrimSpace(s)
			}
			continue
		}
		filtered[k] = v
	}
	if _, hasT := filtered["scope_type"]; hasT || filtered["scope_id"] != nil {
		rawT := fmt.Sprint(filtered["scope_type"])
		rawID := fmt.Sprint(filtered["scope_id"])
		if err := ValidateGovernanceScope(rawT, rawID); err != nil {
			return err
		}
		st, sid := NormalizeGovernanceScope(rawT, rawID)
		filtered["scope_type"] = st
		filtered["scope_id"] = sid
		if st == ScopeCommon {
			filtered["scope_label"] = "Common"
		}
	}
	if len(filtered) == 0 {
		return nil
	}
	return db.WithContext(ctx).Model(&BrowserGuardRule{}).Where("id = ?", id).Updates(filtered).Error
}

func (m *BrowserAIManager) UpdateLogRuleViolation(ctx context.Context, id, action, status, ruleTriggered string, riskScore int, predictiveRisk, predictedCategory string) error {
	db := m.GetDB()
	if db == nil {
		return nil
	}
	cleanAction := SanitizeDBString(action)
	cleanStatus := SafePromptPreview(status, 250)
	cleanRule := SafePromptPreview(ruleTriggered, 250)
	cleanRisk := SanitizeDBString(predictiveRisk)
	cleanCat := SanitizeDBString(predictedCategory)
	err := db.WithContext(ctx).Model(&BrowserAILog{}).Where("id = ?", id).Updates(map[string]any{
		"action":             cleanAction,
		"status":             cleanStatus,
		"rule_triggered":     cleanRule,
		"risk_score":         riskScore,
		"predictive_risk":    cleanRisk,
		"predicted_category": cleanCat,
	}).Error
	if err != nil {
		return err
	}
	// Keep recent-prompt memory + live Prompt Logs page in sync (Ollama flips Allowed→Blocked
	// after InterceptPrompt already published the row).
	var published *BrowserAILog
	m.promptPersistMu.Lock()
	for i := range m.recentPromptLogs {
		if m.recentPromptLogs[i].ID != id {
			continue
		}
		m.recentPromptLogs[i].Action = cleanAction
		m.recentPromptLogs[i].Status = cleanStatus
		m.recentPromptLogs[i].RuleTriggered = cleanRule
		m.recentPromptLogs[i].RiskScore = riskScore
		m.recentPromptLogs[i].PredictiveRisk = cleanRisk
		m.recentPromptLogs[i].PredictedCategory = cleanCat
		cp := m.recentPromptLogs[i]
		published = &cp
		break
	}
	m.promptPersistMu.Unlock()
	if published == nil {
		var row BrowserAILog
		if db.WithContext(ctx).Where("id = ?", id).First(&row).Error == nil {
			m.rememberRecentPromptLog(row)
			published = &row
		}
	}
	m.invalidateLogsPage()
	if published != nil {
		m.publishPromptLogPage(*published, false)
	}
	return nil
}

func (m *BrowserAIManager) DeleteRule(ctx context.Context, id string) error {
	db := m.GetDB()
	if db == nil {
		return fmt.Errorf("database not initialized")
	}
	return db.WithContext(ctx).Where("id = ?", id).Delete(&BrowserGuardRule{}).Error
}

// unifySharedLogAutoDelete keeps Prompt Logs and Search Logs on one auto-delete
// switch and one retention period. Returns true when the stored fields differed.
func unifySharedLogAutoDelete(ctrl *BrowserControlSettings) bool {
	if ctrl == nil {
		return false
	}
	on := ctrl.PromptLogAutoDelete || ctrl.SearchLogAutoDelete
	retention := ctrl.PromptLogRetention
	if ctrl.PromptLogAutoDelete && strings.TrimSpace(ctrl.PromptLogRetention) != "" {
		retention = ctrl.PromptLogRetention
	} else if ctrl.SearchLogAutoDelete && strings.TrimSpace(ctrl.SearchLogRetention) != "" {
		retention = ctrl.SearchLogRetention
	} else if strings.TrimSpace(retention) == "" {
		retention = ctrl.SearchLogRetention
	}
	retention = normalizeLogRetention(retention)
	changed := ctrl.PromptLogAutoDelete != on || ctrl.SearchLogAutoDelete != on ||
		ctrl.PromptLogRetention != retention || ctrl.SearchLogRetention != retention
	ctrl.PromptLogAutoDelete = on
	ctrl.SearchLogAutoDelete = on
	ctrl.PromptLogRetention = retention
	ctrl.SearchLogRetention = retention
	return changed
}

func normalizeLogRetention(raw string) string {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "1d", "7d", "30d", "90d", "180d", "365d":
		return strings.ToLower(strings.TrimSpace(raw))
	default:
		return "7d"
	}
}

func (m *BrowserAIManager) GetControls(ctx context.Context) (*BrowserControlSettings, error) {
	return m.GetControlsForScope(ctx, ScopeCommon, "", "Common")
}

func defaultBrowserControlSettings(id, scopeType, scopeID, scopeLabel string) BrowserControlSettings {
	st, sid := NormalizeGovernanceScope(scopeType, scopeID)
	if scopeLabel == "" && st == ScopeCommon {
		scopeLabel = "Common"
	}
	if id == "" {
		id = ControlsIDForScope(st, sid)
	}
	return BrowserControlSettings{
		ID:                  id,
		Enabled:             true,
		BlockUpload:         false,
		ScopeType:           st,
		ScopeID:             sid,
		ScopeLabel:          scopeLabel,
		AttachmentRetention: "1h",
		SearchLogAutoDelete: false,
		SearchLogRetention:  "7d",
		PromptLogAutoDelete: false,
		PromptLogRetention:  "7d",
		PolicyVersion:       1,
		UpdatedAt:           time.Now(),
	}
}

// ResolveAgentScopeIdentity enriches email/username/upn from the registered agent
// row. Pinned contact_email always wins so Governance user-assign matches Agents.
func (m *BrowserAIManager) ResolveAgentScopeIdentity(ctx context.Context, agentID, email, username, upn string) (string, string, string) {
	email = strings.TrimSpace(email)
	username = strings.TrimSpace(username)
	upn = strings.TrimSpace(upn)
	agentID = strings.TrimSpace(agentID)
	if agentID == "" {
		return email, username, upn
	}
	contact, adUpn, regUser, pinned, ok := m.cachedAgentScope(ctx, agentID)
	if !ok {
		return email, username, upn
	}
	if strings.EqualFold(regUser, "SYSTEM") || strings.EqualFold(regUser, "LOCAL SERVICE") || strings.EqualFold(regUser, "NETWORK SERVICE") {
		regUser = ""
	}
	if pinned && contact != "" {
		email = contact
	} else {
		email = strings.TrimSpace(firstNonEmpty(email, contact, adUpn))
	}
	upn = strings.TrimSpace(firstNonEmpty(upn, adUpn))
	if strings.EqualFold(username, "SYSTEM") || strings.EqualFold(username, "LOCAL SERVICE") || strings.EqualFold(username, "NETWORK SERVICE") {
		username = ""
	}
	username = strings.TrimSpace(firstNonEmpty(username, regUser))
	return email, username, upn
}

// cachedAgentScope loads only the identity columns Guard prediction needs.
// GetAgent also reconciles offline state with TCP probes and must not run on the Send path.
func (m *BrowserAIManager) cachedAgentScope(ctx context.Context, agentID string) (contact, adUpn, regUser string, pinned bool, ok bool) {
	m.mu.RLock()
	if m.agentScopeCache != nil {
		if hit, found := m.agentScopeCache[agentID]; found && time.Since(hit.at) < 2*time.Second {
			m.mu.RUnlock()
			return hit.email, hit.upn, hit.username, hit.pinned, true
		}
	}
	m.mu.RUnlock()
	db := m.GetDB()
	if db == nil {
		return "", "", "", false, false
	}
	var ag BrowserAIAgent
	if err := db.WithContext(ctx).Select("id", "contact_email", "contact_email_pinned", "ad_upn", "ad_domain", "username", "domain_user").Where("id = ?", agentID).First(&ag).Error; err != nil {
		return "", "", "", false, false
	}
	entry := agentScopeCacheEntry{
		email:      strings.TrimSpace(ag.ContactEmail),
		username:   strings.TrimSpace(firstNonEmpty(ag.Username, ag.DomainUser)),
		upn:        strings.TrimSpace(ag.ADUpn),
		adDomain:   strings.TrimSpace(ag.ADDomain),
		domainUser: strings.TrimSpace(firstNonEmpty(ag.DomainUser, ag.Username)),
		pinned:     ag.ContactEmailPinned,
		at:         time.Now(),
	}
	m.mu.Lock()
	if m.agentScopeCache == nil {
		m.agentScopeCache = map[string]agentScopeCacheEntry{}
	}
	if len(m.agentScopeCache) > 256 {
		m.agentScopeCache = map[string]agentScopeCacheEntry{}
	}
	m.agentScopeCache[agentID] = entry
	m.mu.Unlock()
	return entry.email, entry.upn, entry.username, entry.pinned, true
}

func (m *BrowserAIManager) cachedAgentLogIdentity(ctx context.Context, agentID string) (adDomain, adUpn, domainUser string, ok bool) {
	_, adUpn, _, _, ok = m.cachedAgentScope(ctx, agentID)
	if !ok {
		return "", "", "", false
	}
	m.mu.RLock()
	hit, found := m.agentScopeCache[agentID]
	m.mu.RUnlock()
	if !found {
		return "", adUpn, "", false
	}
	return hit.adDomain, hit.upn, hit.domainUser, true
}

func normalizeAgentControlSettings(row *BrowserControlSettings) {
	if row == nil {
		return
	}
	if row.AttachmentRetention == "" {
		row.AttachmentRetention = "1h"
	}
	if row.SearchLogRetention == "" {
		row.SearchLogRetention = "7d"
	}
	if row.PromptLogRetention == "" {
		row.PromptLogRetention = "7d"
	}
	if row.PolicyVersion <= 0 {
		row.PolicyVersion = 1
	}
}

// GetControlsForAgent returns the effective controls for the Guard laptop:
// Common, then Customer → BU → Team → User overrides layered per field
// (most specific wins). Never auto-creates a scoped row.
func (m *BrowserAIManager) GetControlsForAgent(ctx context.Context, agentEmail, agentUsername, agentUPN string, org *AgentOrgContext) (*BrowserControlSettings, error) {
	common, err := m.GetControlsForScope(ctx, ScopeCommon, "", "Common")
	if err != nil || common == nil {
		return common, err
	}
	db := m.GetDB()
	if db == nil {
		return common, nil
	}
	m.ensureGovernanceScopeColumns(ctx)
	if org == nil {
		org = m.ResolveAgentOrgContext(ctx, agentEmail, agentUsername, agentUPN)
	}
	m.mu.RLock()
	if m.controlOverrides != nil && time.Since(m.controlOverridesAt) < 2*time.Second {
		rows := append([]BrowserControlSettings(nil), m.controlOverrides...)
		m.mu.RUnlock()
		if len(rows) == 0 {
			return common, nil
		}
		return m.resolveControlsForAgent(ctx, common, rows, agentEmail, agentUsername, agentUPN, org)
	}
	m.mu.RUnlock()
	var rows []BrowserControlSettings
	if err := db.WithContext(ctx).
		Where("scope_type IN ?", []string{ScopeUser, ScopeTeam, ScopeBusinessUnit, ScopeCustomer}).
		Find(&rows).Error; err != nil || len(rows) == 0 {
		m.mu.Lock()
		m.controlOverrides = []BrowserControlSettings{}
		m.controlOverridesAt = time.Now()
		m.mu.Unlock()
		return common, nil
	}
	m.mu.Lock()
	m.controlOverrides = append([]BrowserControlSettings(nil), rows...)
	m.controlOverridesAt = time.Now()
	m.mu.Unlock()
	return m.resolveControlsForAgent(ctx, common, rows, agentEmail, agentUsername, agentUPN, org)
}

func (m *BrowserAIManager) GetControlsForScope(ctx context.Context, scopeType, scopeID, scopeLabel string) (*BrowserControlSettings, error) {
	db := m.GetDB()
	st, sid := NormalizeGovernanceScope(scopeType, scopeID)
	id := ControlsIDForScope(st, sid)
	if db == nil {
		ctrl := defaultBrowserControlSettings(id, st, sid, scopeLabel)
		return &ctrl, nil
	}
	if st == ScopeCommon {
		m.mu.RLock()
		if m.controlsCache != nil && time.Since(m.controlsCacheAt) < 2*time.Second {
			cached := *m.controlsCache
			m.mu.RUnlock()
			return &cached, nil
		}
		m.mu.RUnlock()
	}
	m.ensureGovernanceScopeColumns(ctx)
	if st != ScopeCommon {
		// Customer / BU / Team / User: Common + this scope's own overrides only.
		return m.effectiveControlsForScope(ctx, st, sid, scopeLabel)
	}
	m.controlsLoad.Lock()
	defer m.controlsLoad.Unlock()
	m.mu.RLock()
	if m.controlsCache != nil && time.Since(m.controlsCacheAt) < 2*time.Second {
		cached := *m.controlsCache
		m.mu.RUnlock()
		return &cached, nil
	}
	m.mu.RUnlock()
	var ctrl BrowserControlSettings
	err := db.WithContext(ctx).Where("id = ?", id).First(&ctrl).Error
	if err != nil {
		ctrl = defaultBrowserControlSettings(id, st, sid, scopeLabel)
		if createErr := db.WithContext(ctx).Create(&ctrl).Error; createErr != nil {
			return &ctrl, createErr
		}
	}
	if ctrl.AttachmentRetention == "" {
		ctrl.AttachmentRetention = "1h"
	}
	if ctrl.SearchLogRetention == "" {
		ctrl.SearchLogRetention = "7d"
	}
	if ctrl.PromptLogRetention == "" {
		ctrl.PromptLogRetention = "7d"
	}
	if ctrl.PolicyVersion <= 0 {
		ctrl.PolicyVersion = 1
	}
	fillControlMessageDefaults(&ctrl)
	if ctrl.ScopeType == "" {
		ctrl.ScopeType = st
		ctrl.ScopeID = sid
	}
	m.mu.Lock()
	cached := ctrl
	m.controlsCache = &cached
	m.controlsCacheAt = time.Now()
	m.mu.Unlock()
	if unifySharedLogAutoDelete(&ctrl) {
		// Persist heal async — never UPDATE on the Guard GET hot path.
		go func(id string, c BrowserControlSettings, st, sid string) {
			dbg := m.GetDB()
			if dbg == nil {
				return
			}
			_ = dbg.WithContext(context.Background()).Model(&BrowserControlSettings{}).Where("id = ?", id).Updates(map[string]any{
				"prompt_log_auto_delete": c.PromptLogAutoDelete,
				"search_log_auto_delete": c.SearchLogAutoDelete,
				"prompt_log_retention":   c.PromptLogRetention,
				"search_log_retention":   c.SearchLogRetention,
				"scope_type":             st,
				"scope_id":               sid,
			}).Error
		}(id, ctrl, st, sid)
	}
	return &ctrl, nil
}

func (m *BrowserAIManager) UpdateControls(ctx context.Context, updates map[string]any) (*BrowserControlSettings, error) {
	scopeType, _ := updates["scope_type"].(string)
	scopeID, _ := updates["scope_id"].(string)
	scopeLabel, _ := updates["scope_label"].(string)
	return m.UpdateControlsForScope(ctx, scopeType, scopeID, scopeLabel, updates)
}

func (m *BrowserAIManager) UpdateControlsForScope(ctx context.Context, scopeType, scopeID, scopeLabel string, updates map[string]any) (*BrowserControlSettings, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	m.ensureGovernanceScopeColumns(ctx)
	if err := ValidateGovernanceScope(scopeType, scopeID); err != nil {
		return nil, err
	}
	st, sid := NormalizeGovernanceScope(scopeType, scopeID)
	id := ControlsIDForScope(st, sid)

	var ctrl BrowserControlSettings
	needCreate := false
	var existingOverrides []string
	var existingRows []BrowserControlSettings
	if err := db.WithContext(ctx).Where("id = ?", id).Limit(1).Find(&existingRows).Error; err == nil && len(existingRows) > 0 {
		ctrl = existingRows[0]
	}
	if len(existingRows) == 0 {
		seed, seedErr := m.GetControlsForScope(ctx, st, sid, scopeLabel)
		if seedErr != nil || seed == nil {
			return nil, fmt.Errorf("controls row missing for scope %s/%s", st, sid)
		}
		ctrl = *seed
		if st != ScopeCommon {
			// First override at this scope: row is created below with only the
			// fields being changed marked as overridden.
			needCreate = true
			ctrl.ID = id
			ctrl.ScopeType = st
			ctrl.ScopeID = sid
			ctrl.ScopeLabel = strings.TrimSpace(scopeLabel)
			ctrl.OverriddenFields = ""
		}
	} else if st != ScopeCommon {
		common, _ := m.GetControlsForScope(ctx, ScopeCommon, "", "Common")
		existingOverrides = m.scopedOverrideFields(ctx, &ctrl, common)
		if len(existingOverrides) > 0 {
			// Base later merges (e.g. log retention) on effective values, not on
			// stale non-overridden copies stored in the row.
			if eff, effErr := m.effectiveControlsForScope(ctx, st, sid, scopeLabel); effErr == nil && eff != nil {
				ctrl = *eff
			}
		}
		if len(existingOverrides) == 0 {
			// Legacy snapshot identical to Common was removed — start fresh.
			if eff, effErr := m.effectiveControlsForScope(ctx, st, sid, scopeLabel); effErr == nil && eff != nil {
				ctrl = *eff
			}
			ctrl.ID = id
			ctrl.ScopeType = st
			ctrl.ScopeID = sid
			ctrl.OverriddenFields = ""
			var count int64
			db.WithContext(ctx).Model(&BrowserControlSettings{}).Where("id = ?", id).Count(&count)
			needCreate = count == 0
		}
	}

	allowed := map[string]bool{
		"enabled":                           true,
		"block_upload":                      true,
		"upload_warning":                    true,
		"attachment_retention":              true,
		"search_log_auto_delete":            true,
		"search_log_retention":              true,
		"prompt_log_auto_delete":            true,
		"prompt_log_retention":              true,
		"enforce_corporate_domains":         true,
		"corporate_email_domains":           true,
		"allowed_workspace_ids":             true,
		"corporate_block_message":           true,
		"corporate_target_websites":         true,
		"policy_version":                    true,
		"block_clipboard":                   true,
		"block_drag_drop":                   true,
		"block_download":                    true,
		"governance_target_websites":        true,
		"governance_block_message":          true,
		"upload_target_websites":            true,
		"clipboard_target_websites":         true,
		"drag_drop_target_websites":         true,
		"download_target_websites":          true,
		"clipboard_block_message":           true,
		"drag_drop_block_message":           true,
		"download_block_message":            true,
		"block_file_extension":              true,
		"file_extension_mode":               true,
		"restricted_file_extensions":        true,
		"allowed_file_extensions":           true,
		"file_extension_block_message":      true,
		"file_extension_target_websites":    true,
		"block_screenshot":                  true,
		"screenshot_block_message":          true,
		"screenshot_target_websites":        true,
		"enable_ollama_inspection":          true,
		"ollama_inspection_target_websites": true,
		"ollama_block_message":              true,
		"enable_prompt_optimization":        true,
	}
	filtered := map[string]any{}
	for k, v := range updates {
		if !allowed[k] {
			continue
		}
		if k == "corporate_email_domains" {
			raw, ok := v.(string)
			if !ok {
				return nil, fmt.Errorf("corporate_email_domains must be a string")
			}
			domains := strings.FieldsFunc(raw, func(r rune) bool {
				return r == ',' || r == ';' || r == '\n' || r == '\r' || r == ' ' || r == '\t'
			})
			normalized := make([]string, 0, len(domains))
			seen := make(map[string]bool, len(domains))
			for _, domain := range domains {
				clean := normalizeCorporateEmailDomain(domain)
				if clean == "" {
					return nil, fmt.Errorf("invalid corporate email domain %q", domain)
				}
				if !seen[clean] {
					seen[clean] = true
					normalized = append(normalized, clean)
				}
			}
			filtered[k] = strings.Join(normalized, ", ")
			continue
		}
		if k == "upload_warning" || k == "corporate_email_domains" || k == "allowed_workspace_ids" || k == "corporate_block_message" || k == "corporate_target_websites" || k == "governance_target_websites" || k == "governance_block_message" || k == "upload_target_websites" || k == "clipboard_target_websites" || k == "drag_drop_target_websites" || k == "download_target_websites" || k == "clipboard_block_message" || k == "drag_drop_block_message" || k == "download_block_message" || k == "file_extension_mode" || k == "restricted_file_extensions" || k == "allowed_file_extensions" || k == "file_extension_block_message" || k == "file_extension_target_websites" || k == "screenshot_block_message" || k == "screenshot_target_websites" || k == "ollama_inspection_target_websites" || k == "ollama_block_message" {
			if s, ok := v.(string); ok {
				s = strings.TrimSpace(s)
				switch k {
				case "corporate_target_websites", "governance_target_websites", "upload_target_websites",
					"clipboard_target_websites", "drag_drop_target_websites", "download_target_websites",
					"file_extension_target_websites", "screenshot_target_websites",
					"ollama_inspection_target_websites":
					s = normalizePolicyTargetWebsites(s)
				}
				filtered[k] = s
				continue
			}
		}
		if k == "policy_version" {
			switch pv := v.(type) {
			case float64:
				filtered[k] = int(pv)
			case int:
				filtered[k] = pv
			}
			continue
		}
		if k == "attachment_retention" {
			if s, ok := v.(string); ok {
				s = strings.ToLower(strings.TrimSpace(s))
				switch s {
				case "10m", "1h", "2h", "1d", "7d":
					filtered[k] = s
				default:
					filtered[k] = "1h"
				}
				continue
			}
		}
		if k == "search_log_retention" || k == "prompt_log_retention" {
			if s, ok := v.(string); ok {
				s = strings.ToLower(strings.TrimSpace(s))
				switch s {
				case "1d", "7d", "30d", "90d", "180d", "365d":
					filtered[k] = s
				default:
					filtered[k] = "7d"
				}
				continue
			}
		}
		filtered[k] = v
	}
	if _, ok := filtered["prompt_log_auto_delete"]; ok || filtered["search_log_auto_delete"] != nil ||
		filtered["prompt_log_retention"] != nil || filtered["search_log_retention"] != nil {
		on := ctrl.PromptLogAutoDelete || ctrl.SearchLogAutoDelete
		if v, ok := filtered["prompt_log_auto_delete"].(bool); ok {
			on = v
		} else if v, ok := filtered["search_log_auto_delete"].(bool); ok {
			on = v
		}
		retention := ctrl.PromptLogRetention
		if s, ok := filtered["prompt_log_retention"].(string); ok && s != "" {
			retention = s
		} else if s, ok := filtered["search_log_retention"].(string); ok && s != "" {
			retention = s
		}
		retention = normalizeLogRetention(retention)
		filtered["prompt_log_auto_delete"] = on
		filtered["search_log_auto_delete"] = on
		filtered["prompt_log_retention"] = retention
		filtered["search_log_retention"] = retention
	}
	if st != ScopeCommon {
		changed := make([]string, 0, len(filtered)+len(existingOverrides))
		changed = append(changed, existingOverrides...)
		for k := range filtered {
			if !controlsMetaFields[k] {
				changed = append(changed, k)
			}
		}
		filtered["overridden_fields"] = joinOverriddenFields(changed)
	} else {
		filtered["overridden_fields"] = ""
	}
	filtered["updated_at"] = time.Now()
	filtered["scope_type"] = st
	filtered["scope_id"] = sid
	if strings.TrimSpace(scopeLabel) != "" {
		filtered["scope_label"] = strings.TrimSpace(scopeLabel)
	} else if st == ScopeCommon {
		filtered["scope_label"] = "Common"
	}

	if needCreate {
		ctrl.OverriddenFields, _ = filtered["overridden_fields"].(string)
		ctrl.UpdatedAt = time.Now()
		if err := db.WithContext(ctx).Create(&ctrl).Error; err != nil {
			return nil, err
		}
	}
	if err := db.WithContext(ctx).Model(&BrowserControlSettings{}).Where("id = ?", id).Updates(filtered).Error; err != nil {
		return nil, err
	}
	if st != ScopeCommon {
		return m.effectiveControlsForScope(ctx, st, sid, scopeLabel)
	}
	if err := db.WithContext(ctx).Where("id = ?", id).First(&ctrl).Error; err != nil {
		return nil, err
	}
	if ctrl.AttachmentRetention == "" {
		ctrl.AttachmentRetention = "1h"
	}
	if ctrl.SearchLogRetention == "" {
		ctrl.SearchLogRetention = "7d"
	}
	if ctrl.PromptLogRetention == "" {
		ctrl.PromptLogRetention = "7d"
	}
	if ctrl.PolicyVersion <= 0 {
		ctrl.PolicyVersion = 1
	}
	m.invalidateControlsCache()
	return &ctrl, nil
}

func normalizeCorporateEmailDomain(raw string) string {
	domain := strings.TrimSpace(strings.ToLower(raw))
	if i := strings.Index(domain, "://"); i >= 0 {
		domain = domain[i+3:]
	}
	domain = strings.Split(domain, "/")[0]
	domain = strings.Split(domain, "?")[0]
	domain = strings.Split(domain, "#")[0]
	if i := strings.LastIndex(domain, ":"); i > 0 {
		maybePort := domain[i+1:]
		if maybePort != "" && strings.Trim(maybePort, "0123456789") == "" {
			domain = domain[:i]
		}
	}
	domain = strings.TrimLeft(domain, "*@.")
	domain = strings.TrimPrefix(domain, "www.")
	domain = strings.TrimLeft(domain, "*@.")
	domain = strings.TrimRight(domain, ".")
	if domain == "" || strings.ContainsAny(domain, "*/:@\\ \t\r\n") {
		return ""
	}
	ascii, err := idna.Lookup.ToASCII(domain)
	if err != nil || len(ascii) > 253 || !pacHostSafe.MatchString(ascii) || strings.Contains(ascii, "..") {
		return ""
	}
	for _, label := range strings.Split(ascii, ".") {
		if label == "" || len(label) > 63 || strings.HasPrefix(label, "-") || strings.HasSuffix(label, "-") {
			return ""
		}
	}
	return ascii
}

// areRelatedAIHosts is intentionally not a product sibling map.
// Monitoring uses only Target Websites (exact host or subdomain of a configured target).
func areRelatedAIHosts(h1, h2 string) bool {
	h1 = strings.TrimPrefix(strings.ToLower(h1), "www.")
	h2 = strings.TrimPrefix(strings.ToLower(h2), "www.")
	return h1 != "" && h1 == h2
}

func corporateTargetFilterMatches(filter, provider, pageURL string) bool {
	provider = strings.TrimSpace(provider)
	pageHost := ""
	trimmedURL := strings.TrimSpace(pageURL)
	if trimmedURL != "" {
		if parsed, err := url.Parse(trimmedURL); err == nil && parsed.IsAbs() {
			pageHost = NormalizeDomain(parsed.Hostname())
		} else {
			pageHost = NormalizeDomain(trimmedURL)
		}
	}
	providerHost := NormalizeDomain(provider)
	tokens := strings.FieldsFunc(filter, func(r rune) bool {
		return r == ',' || r == ';' || r == ' ' || r == '\t' || r == '\n' || r == '\r'
	})
	for _, token := range tokens {
		target := strings.TrimSpace(token)
		if target == "" || strings.EqualFold(target, "none") {
			continue
		}
		targetHost := NormalizeDomain(target)
		if targetHost == "" {
			if provider != "" && strings.EqualFold(provider, target) {
				return true
			}
			continue
		}
		if pageHost != "" {
			// Exact host or subdomain of the configured target only (no middle/prefix false positives).
			if pageHost == targetHost || strings.HasSuffix(pageHost, "."+targetHost) {
				return true
			}
			if areRelatedAIHosts(pageHost, targetHost) {
				return true
			}
			if provider != "" && (strings.EqualFold(provider, target) || strings.EqualFold(provider, targetHost)) {
				return true
			}
			continue
		}
		providerLabelMatches := providerHost == targetHost
		if !providerLabelMatches {
			labels := strings.Split(targetHost, ".")
			for _, label := range labels[:len(labels)-1] {
				if strings.EqualFold(provider, label) {
					providerLabelMatches = true
					break
				}
			}
		}
		if providerLabelMatches {
			return true
		}
	}
	return false
}

// AuthorizeAISession evaluates an employee's logged-in AI session against configured corporate domains and workspace IDs.
func (m *BrowserAIManager) AuthorizeAISession(ctx context.Context, req AuthorizeAISessionRequest) (*AuthorizeAISessionResponse, error) {
	ctrl, err := m.GetControls(ctx)
	if err != nil {
		return nil, err
	}
	return authorizeAISessionWithControls(ctrl, req), nil
}

// AuthorizeAISessionForAgent evaluates the session against the controls that apply
// to this agent's scope (Customer / BU / Team / User overrides on top of Common).
func (m *BrowserAIManager) AuthorizeAISessionForAgent(ctx context.Context, req AuthorizeAISessionRequest, agentID, email, username, upn string) (*AuthorizeAISessionResponse, error) {
	email, username, upn = m.ResolveAgentScopeIdentity(ctx, agentID, email, username, upn)
	org := m.ResolveAgentOrgContext(ctx, email, username, upn)
	// Persist AI login email for Agents → Email → Secondary (independent of decision).
	_ = m.RecordAgentSeenAIEmail(ctx, agentID, req.UserEmail, req.Provider)
	ctrl, err := m.GetControlsForAgent(ctx, email, username, upn, org)
	if err != nil || ctrl == nil {
		return m.AuthorizeAISession(ctx, req)
	}
	return authorizeAISessionWithControls(ctrl, req), nil
}

// RecordAgentSeenAIEmail merges one scraped AI-site login into the agent row.
func (m *BrowserAIManager) RecordAgentSeenAIEmail(ctx context.Context, agentID, userEmail, platform string) error {
	em := normalizeSeenEmail(userEmail)
	if !looksLikeEmailAddr(em) || strings.TrimSpace(agentID) == "" {
		return nil
	}
	db := m.GetDB()
	if db == nil {
		return nil
	}
	var agent BrowserAIAgent
	if err := db.WithContext(ctx).Where("id = ?", strings.TrimSpace(agentID)).First(&agent).Error; err != nil {
		return nil
	}
	now := time.Now().UTC().Format(time.RFC3339)
	merged := mergeAgentSeenAIEmails(agent.SeenAIEmails, AgentSeenAIEmails{{
		Email:      em,
		Platform:   strings.TrimSpace(platform),
		LastSeenAt: now,
	}})
	return db.WithContext(ctx).Model(&BrowserAIAgent{}).
		Where("id = ?", agent.ID).
		Update("seen_ai_emails", merged).Error
}

func authorizeAISessionWithControls(ctrl *BrowserControlSettings, req AuthorizeAISessionRequest) *AuthorizeAISessionResponse {
	policyVer := 1
	if ctrl.PolicyVersion > 0 {
		policyVer = ctrl.PolicyVersion
	}

	// 1. If corporate domain enforcement is turned off, always allow
	if !ctrl.EnforceCorporateDomains {
		return &AuthorizeAISessionResponse{
			Decision:      "allow",
			ReasonCode:    "POLICY_NOT_ENFORCED",
			Message:       "Corporate domain enforcement is currently inactive.",
			PolicyVersion: policyVer,
		}
	}

	// 1b. Check if this target website is subject to corporate domain enforcement.
	// Empty / "none" = no sites selected (do not enforce globally). "all" / "*" = every site.
	targetFilter := strings.TrimSpace(strings.ToLower(ctrl.CorporateTargetWebsites))
	if targetFilter == "" || targetFilter == "none" {
		return &AuthorizeAISessionResponse{
			Decision:      "allow",
			ReasonCode:    "TARGET_NOT_RESTRICTED",
			Message:       "Corporate domain enforcement has no target websites selected.",
			PolicyVersion: policyVer,
		}
	}
	if targetFilter != "all" && targetFilter != "*" {
		if !corporateTargetFilterMatches(targetFilter, req.Provider, req.PageURL) {
			return &AuthorizeAISessionResponse{
				Decision:      "allow",
				ReasonCode:    "TARGET_NOT_RESTRICTED",
				Message:       "Corporate domain enforcement is not required on this target website.",
				PolicyVersion: policyVer,
			}
		}
	}

	// 2. Parse configured corporate domains
	var configuredDomains []string
	allowedDomainMap := make(map[string]bool)
	rawDomains := strings.FieldsFunc(ctrl.CorporateEmailDomains, func(r rune) bool {
		return r == ',' || r == ';' || r == '\n' || r == '\r' || r == ' ' || r == '\t'
	})
	for _, d := range rawDomains {
		clean := normalizeCorporateEmailDomain(d)
		if clean != "" && !allowedDomainMap[clean] {
			allowedDomainMap[clean] = true
			configuredDomains = append(configuredDomains, clean)
		}
	}

	// If no corporate domains are configured yet, do not block
	if len(configuredDomains) == 0 {
		return &AuthorizeAISessionResponse{
			Decision:      "allow",
			ReasonCode:    "NO_DOMAINS_CONFIGURED",
			Message:       "No corporate email domains have been configured yet.",
			PolicyVersion: policyVer,
		}
	}

	// 3. Extract and normalize the incoming user's email domain
	rawEmailDomain := strings.TrimSpace(req.EmailDomain)
	if rawEmailDomain == "" && req.UserEmail != "" {
		parts := strings.Split(strings.TrimSpace(strings.ToLower(req.UserEmail)), "@")
		if len(parts) > 1 {
			rawEmailDomain = strings.TrimSpace(parts[1])
		}
	}
	emailDomain := normalizeCorporateEmailDomain(rawEmailDomain)
	if rawEmailDomain != "" && emailDomain == "" {
		return &AuthorizeAISessionResponse{
			Decision:      "block",
			ReasonCode:    "INVALID_EMAIL_DOMAIN",
			Message:       "The detected account email domain is invalid and cannot be authorized.",
			PolicyVersion: policyVer,
		}
	}

	// 4. Parse configured allowed workspace IDs
	var allowedWorkspaceMap map[string]bool
	rawWorkspaces := strings.FieldsFunc(ctrl.AllowedWorkspaceIDs, func(r rune) bool {
		return r == ',' || r == ';' || r == '\n' || r == '\r' || r == ' ' || r == '\t'
	})
	if len(rawWorkspaces) > 0 {
		allowedWorkspaceMap = make(map[string]bool)
		for _, w := range rawWorkspaces {
			wClean := strings.TrimSpace(w)
			if wClean != "" {
				allowedWorkspaceMap[strings.ToLower(wClean)] = true
			}
		}
	}

	reqWorkspace := strings.TrimSpace(strings.ToLower(req.WorkspaceID))

	// If session domain is not yet detected (e.g. login/landing page), allow through so they can authenticate
	if emailDomain == "" {
		if reqWorkspace != "" && allowedWorkspaceMap != nil {
			if !allowedWorkspaceMap[reqWorkspace] {
				return &AuthorizeAISessionResponse{
					Decision:      "block",
					ReasonCode:    "UNAUTHORIZED_WORKSPACE",
					Message:       fmt.Sprintf("Workspace '%s' is not authorized for corporate use.", req.WorkspaceID),
					PolicyVersion: policyVer,
				}
			}
		}
		return &AuthorizeAISessionResponse{
			Decision:      "allow",
			ReasonCode:    "PENDING_AUTHENTICATION",
			Message:       "Awaiting user authentication to verify domain.",
			PolicyVersion: policyVer,
		}
	}

	// 5. Check if domain is authorized
	domainAllowed := allowedDomainMap[emailDomain]
	if !domainAllowed {
		for cd := range allowedDomainMap {
			if strings.HasSuffix(emailDomain, "."+cd) {
				domainAllowed = true
				break
			}
			if !strings.Contains(cd, ".") && (strings.HasPrefix(emailDomain, cd+".") || emailDomain == cd+".com" || strings.Contains(emailDomain, "."+cd+".")) {
				domainAllowed = true
				break
			}
		}
	}

	if !domainAllowed {
		blockMsg := strings.TrimSpace(ctrl.CorporateBlockMessage)
		if blockMsg == "" {
			blockMsg = fmt.Sprintf("Corporate policy restricts access to authorized domains (@%s). Personal account (@%s) is blocked.", strings.Join(configuredDomains, ", @"), emailDomain)
		}
		return &AuthorizeAISessionResponse{
			Decision:      "block",
			ReasonCode:    "UNAUTHORIZED_DOMAIN",
			Message:       blockMsg,
			PolicyVersion: policyVer,
		}
	}

	// 6. Check workspace restriction if configured
	if allowedWorkspaceMap != nil && len(allowedWorkspaceMap) > 0 {
		if reqWorkspace == "" || !allowedWorkspaceMap[reqWorkspace] {
			workspaceLabel := strings.TrimSpace(req.WorkspaceID)
			if workspaceLabel == "" {
				workspaceLabel = "(not detected)"
			}
			return &AuthorizeAISessionResponse{
				Decision:      "block",
				ReasonCode:    "UNAUTHORIZED_WORKSPACE",
				Message:       fmt.Sprintf("Workspace '%s' is not on the corporate approved list.", workspaceLabel),
				PolicyVersion: policyVer,
			}
		}
	}

	provTitle := strings.TrimSpace(req.Provider)
	if provTitle == "" {
		provTitle = "AI"
	} else if len(provTitle) > 1 {
		provTitle = strings.ToUpper(provTitle[:1]) + provTitle[1:]
	}

	return &AuthorizeAISessionResponse{
		Decision:      "allow",
		ReasonCode:    "APPROVED_WORKSPACE",
		Message:       fmt.Sprintf("Corporate %s workspace verified.", provTitle),
		PolicyVersion: policyVer,
	}
}

func (m *BrowserAIManager) GetTargets(ctx context.Context) ([]BrowserTargetWebsite, error) {
	var targets []BrowserTargetWebsite
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("browser AI database is not connected")
	}
	m.mu.RLock()
	if m.targetsCache != nil && time.Since(m.targetsCacheAt) < 2*time.Second {
		targets = append([]BrowserTargetWebsite(nil), m.targetsCache...)
		m.mu.RUnlock()
		return targets, nil
	}
	m.mu.RUnlock()
	m.targetsLoad.Lock()
	defer m.targetsLoad.Unlock()
	m.mu.RLock()
	if m.targetsCache != nil && time.Since(m.targetsCacheAt) < 2*time.Second {
		targets = append([]BrowserTargetWebsite(nil), m.targetsCache...)
		m.mu.RUnlock()
		return targets, nil
	}
	m.mu.RUnlock()
	if err := db.WithContext(ctx).Order("domain ASC").Find(&targets).Error; err != nil {
		return targets, err
	}
	// Heal status vs block_site/monitored drift in MEMORY only.
	// Never UPDATE on GET — concurrent Guard/agent polls were N-writing SQLite on every
	// /targets call (30–300s hangs, heartbeat timeouts, predict starved of Target map).
	healIDs := make([]string, 0, 8)
	healWant := make(map[string]string, 8)
	for i := range targets {
		t := &targets[i]
		want := "MONITORED"
		if t.BlockSite {
			want = "BLOCKED"
		} else if !t.Monitored {
			want = "PAUSED"
		}
		if t.Status != want {
			t.Status = want
			healIDs = append(healIDs, t.ID)
			healWant[t.ID] = want
		}
	}
	if len(healIDs) > 0 {
		go func(ids []string, want map[string]string) {
			dbg := m.GetDB()
			if dbg == nil {
				return
			}
			bg := context.Background()
			for _, id := range ids {
				_ = dbg.WithContext(bg).Model(&BrowserTargetWebsite{}).Where("id = ?", id).Update("status", want[id]).Error
			}
		}(append([]string(nil), healIDs...), healWant)
	}
	m.mu.Lock()
	m.targetsCache = append([]BrowserTargetWebsite(nil), targets...)
	m.targetsCacheAt = time.Now()
	m.mu.Unlock()
	return targets, nil
}

func sanitizeProxyAddr(raw string) string {
	s := strings.TrimSpace(raw)
	if s == "" || len(s) > 80 || !pacProxyAddrSafe.MatchString(s) {
		return defaultProxyAddrFromEnv()
	}
	return s
}

// pacRouteModeFromEnv: all = every host via Guard EXE; targets = admin Target Websites only.
// Default is all so result clicks still reach Guard when the browser extension is disabled.
// DLP/monitor/block/warn/redact stay Target-only inside the proxy regardless of PAC mode.
// No product domain hardcoding — controlled by GATEWAY_PAC_ROUTE_MODE / PAC_ROUTE_MODE.
func pacRouteModeFromEnv() string {
	raw := strings.ToLower(strings.TrimSpace(os.Getenv("GATEWAY_PAC_ROUTE_MODE")))
	if raw == "" {
		raw = strings.ToLower(strings.TrimSpace(os.Getenv("PAC_ROUTE_MODE")))
	}
	if raw == "all" || raw == "everything" || raw == "global" {
		return "all"
	}
	if raw == "" {
		return "all"
	}
	return "targets"
}

func localBypassPAC() string {
	return `    if (isPlainHostName(host) || host === "127.0.0.1" || host === "localhost"
        || host === "::1" || shExpMatch(host, "10.*")
        || shExpMatch(host, "192.168.*") || shExpMatch(host, "172.16.*")
        || shExpMatch(host, "172.17.*") || shExpMatch(host, "172.18.*")
        || shExpMatch(host, "172.19.*") || shExpMatch(host, "172.2*.*")
        || shExpMatch(host, "172.30.*") || shExpMatch(host, "172.31.*")
        || shExpMatch(host, "*.local") || shExpMatch(host, "*.lan")) {
        return "DIRECT";
    }

`
}

// internalTargetsPAC routes admin Targets on internal hosts (intranet AI) through the
// proxy before the LAN bypass sends them DIRECT. Loopback / Raksha server excluded.
func internalTargetsPAC(hosts []string, proxyAddr string) string {
	var picked []string
	for _, h := range hosts {
		h = strings.ToLower(strings.TrimSpace(h))
		if h == "" || IsRakshaOwnHost(h) {
			continue
		}
		if !strings.Contains(h, ".") && !strings.Contains(h, ":") || IsInternalHostOrDomain(h) {
			picked = append(picked, h)
		}
	}
	if len(picked) == 0 {
		return ""
	}
	route := `"PROXY ` + proxyAddr + `; DIRECT"`
	var b strings.Builder
	b.WriteString("    // Admin Targets on internal hosts — explicit Target wins over the LAN bypass.\n")
	b.WriteString("    var internalTargets = {\n")
	for _, h := range picked {
		b.WriteString("        \"" + h + "\": 1,\n")
	}
	b.WriteString("    };\n")
	b.WriteString("    if (internalTargets[host]) return " + route + ";\n")
	b.WriteString("    var idot = host.indexOf(\".\");\n")
	b.WriteString("    while (idot !== -1) {\n")
	b.WriteString("        if (internalTargets[host.substring(idot + 1)]) return " + route + ";\n")
	b.WriteString("        idot = host.indexOf(\".\", idot + 1);\n")
	b.WriteString("    }\n\n")
	return b.String()
}

func emptyPAC(proxyAddr string) string {
	mode := pacRouteModeFromEnv()
	if mode == "all" {
		return `// Gateway Browser AI Guard — GATEWAY_PAC_ROUTE_MODE=all (no targets yet; traffic still via EXE).
function FindProxyForURL(url, host) {
    host = host.toLowerCase();

` + localBypassPAC() + `    return "PROXY ` + proxyAddr + `; DIRECT";
}
`
	}
	return `// Gateway Browser AI Guard — no Target Websites yet (GATEWAY_PAC_ROUTE_MODE=targets).
function FindProxyForURL(url, host) {
    host = host.toLowerCase();
    return "DIRECT";
}
`
}

// minimizePACHosts drops hosts already covered by a parent in the same list.
// Example: example.com + www.example.com → keep example.com only (subdomain match).
// No product hardcoding — purely structural. Cuts PAC size for 1000+ target rows.
func minimizePACHosts(hosts []string) []string {
	if len(hosts) <= 1 {
		return hosts
	}
	set := map[string]bool{}
	for _, h := range hosts {
		h = strings.ToLower(strings.TrimSpace(h))
		if h != "" {
			set[h] = true
		}
	}
	out := make([]string, 0, len(set))
	for h := range set {
		covered := false
		parts := strings.Split(h, ".")
		for i := 1; i < len(parts); i++ {
			parent := strings.Join(parts[i:], ".")
			if set[parent] {
				covered = true
				break
			}
		}
		if !covered {
			out = append(out, h)
		}
	}
	sort.Strings(out)
	return out
}

func buildDomainPAC(hosts []string, proxyAddr string) string {
	mode := pacRouteModeFromEnv()
	hosts = minimizePACHosts(hosts)
	var b strings.Builder
	b.WriteString("// Gateway Browser AI Guard — PAC from env + admin Target Websites (no product hardcode).\n")
	b.WriteString("// GATEWAY_PAC_ROUTE_MODE=" + mode + "\n")
	b.WriteString("// Monitor/Block/Warn/Redact apply ONLY to Target Websites inside the EXE proxy.\n")
	b.WriteString("function FindProxyForURL(url, host) {\n")
	b.WriteString("    host = host.toLowerCase();\n\n")
	b.WriteString(internalTargetsPAC(hosts, proxyAddr))
	b.WriteString(localBypassPAC())
	if mode == "all" {
		b.WriteString("    return \"PROXY ")
		b.WriteString(proxyAddr)
		b.WriteString("; DIRECT\";\n")
		b.WriteString("}\n")
		return b.String()
	}
	b.WriteString("    var aiHosts = [\n")
	for _, d := range hosts {
		b.WriteString("        \"")
		b.WriteString(d)
		b.WriteString("\",\n")
	}
	b.WriteString("    ];\n\n")
	b.WriteString("    for (var i = 0; i < aiHosts.length; i++) {\n")
	b.WriteString("        var d = aiHosts[i];\n")
	b.WriteString("        if (host === d || dnsDomainIs(host, \".\" + d) || shExpMatch(host, \"*.\" + d)) {\n")
	b.WriteString("            // Fail-open: monitored hosts use Guard proxy, with instant DIRECT fallback if connection cuts.\n")
	b.WriteString("            return \"PROXY ")
	b.WriteString(proxyAddr)
	b.WriteString("; DIRECT\";\n")
	b.WriteString("        }\n")
	b.WriteString("    }\n\n")
	b.WriteString("    return \"DIRECT\";\n")
	b.WriteString("}\n")
	return b.String()
}

// pacRelatedAPIHosts: Target Website sibling hardcodes — Gemini/Copilot only.
// ChatGPT/Claude API siblings are NOT auto-added here; admin must add those
// domains, or desktop Apps Monitor expands them on the agent PAC path.
var pacRelatedAPIHosts = map[string][]string{
	"gemini.google.com": {
		"generativelanguage.googleapis.com",
		"alkalimakersuite-pa.clients6.google.com",
		"content-alkalicore-pa.googleapis.com",
		"aitk.googleapis.com",
	},
	"bard.google.com": {
		"generativelanguage.googleapis.com",
		"alkalimakersuite-pa.clients6.google.com",
	},
	"copilot.microsoft.com": {
		"sydney.bing.com",
		"edgeservices.bing.com",
		"substrate.office.com",
		"copilot.cloud.microsoft",
		"cr.m365copilotapp.svc.cloud.microsoft",
		"m365copilotapp.svc.cloud.microsoft",
	},
	"copilot.cloud.microsoft": {
		"sydney.bing.com",
		"edgeservices.bing.com",
		"substrate.office.com",
	},
}

func expandPACRelatedHosts(hosts []string) []string {
	if len(hosts) == 0 {
		return hosts
	}
	seen := map[string]bool{}
	for _, h := range hosts {
		h = strings.ToLower(strings.TrimSpace(h))
		if h != "" {
			seen[h] = true
		}
	}
	var extra []string
	for target, siblings := range pacRelatedAPIHosts {
		target = strings.ToLower(strings.TrimSpace(target))
		present := false
		for h := range seen {
			if h == target || strings.HasSuffix(h, "."+target) {
				present = true
				break
			}
		}
		if !present {
			continue
		}
		for _, sib := range siblings {
			s := NormalizeDomain(sib)
			if s == "" || seen[s] || !pacHostSafe.MatchString(s) {
				continue
			}
			seen[s] = true
			extra = append(extra, s)
		}
	}
	if len(extra) == 0 {
		return hosts
	}
	out := append(append([]string{}, hosts...), extra...)
	sort.Strings(out)
	return out
}

// BuildProxyPAC builds a PAC script from Target Websites that are monitored
// and/or fully blocked (block_site). Empty list means all traffic is DIRECT.
// Never returns an error — a valid PAC is always produced so employee browsers
// are not left without a proxy config (a 500 here used to break Guard).
func (m *BrowserAIManager) BuildProxyPAC(ctx context.Context, proxyAddr string) (string, error) {
	proxyAddr = sanitizeProxyAddr(proxyAddr)
	var targets []BrowserTargetWebsite
	if m != nil && m.db != nil {
		dbCtx := ctx
		if dbCtx == nil {
			dbCtx = context.Background()
		}
		if err := m.db.WithContext(dbCtx).Order("domain ASC").Find(&targets).Error; err != nil {
			return emptyPAC(proxyAddr), nil
		}
	}

	seen := map[string]bool{}
	var hosts []string
	for _, t := range targets {
		// Must route through local Guard proxy to monitor prompts OR lock the whole site.
		if !t.Monitored && !t.BlockSite {
			continue
		}
		d := NormalizeDomain(t.Domain)
		if d == "" || seen[d] {
			continue
		}
		if !pacHostSafe.MatchString(d) {
			continue
		}
		seen[d] = true
		hosts = append(hosts, d)
	}

	hosts = expandPACRelatedHosts(hosts)
	sort.Strings(hosts)

	if len(hosts) == 0 {
		return emptyPAC(proxyAddr), nil
	}

	return buildDomainPAC(hosts, proxyAddr), nil
}

// GetTargetByDomain finds a monitored target matching host or parent domain.
func (m *BrowserAIManager) invalidateTargetsCache() {
	m.mu.Lock()
	m.targetsCache = nil
	m.targetsCacheAt = time.Time{}
	m.mu.Unlock()
}

func (m *BrowserAIManager) invalidateControlsCache() {
	m.mu.Lock()
	m.controlsCache = nil
	m.controlsCacheAt = time.Time{}
	m.controlOverrides = nil
	m.controlOverridesAt = time.Time{}
	m.mu.Unlock()
}

func (m *BrowserAIManager) GetTargetByDomain(ctx context.Context, host string) (*BrowserTargetWebsite, error) {
	host = NormalizeDomain(host)
	if host == "" {
		return nil, nil
	}
	targets, err := m.GetTargets(ctx)
	if err != nil {
		return nil, err
	}
	for i := range targets {
		d := strings.ToLower(strings.TrimSpace(targets[i].Domain))
		if d == "" {
			continue
		}
		if host == d || strings.HasSuffix(host, "."+d) {
			t := targets[i]
			return &t, nil
		}
	}
	return nil, nil
}

func (m *BrowserAIManager) CreateTarget(ctx context.Context, target *BrowserTargetWebsite) error {
	db := m.GetDB()
	if db == nil {
		return fmt.Errorf("database not initialized")
	}
	target.Domain = NormalizeDomain(target.Domain)
	if target.Domain == "" {
		return fmt.Errorf("invalid target domain")
	}
	m.ensureGovernanceScopeColumns(ctx)
	if err := ValidateGovernanceScope(target.ScopeType, target.ScopeID); err != nil {
		return err
	}
	target.ScopeType, target.ScopeID = NormalizeGovernanceScope(target.ScopeType, target.ScopeID)
	target.ScopeLabel = strings.TrimSpace(target.ScopeLabel)
	if target.ScopeType == ScopeCommon {
		target.ScopeLabel = "Common"
	} else if target.ScopeLabel == "" {
		target.ScopeLabel = target.ScopeID
	}
	var dup int64
	dupQ := db.WithContext(ctx).Model(&BrowserTargetWebsite{}).
		Where("domain = ? AND scope_type = ?", target.Domain, target.ScopeType)
	if target.ScopeID == "" {
		dupQ = dupQ.Where(dbdialect.EmptyOrNullColumn(db.Dialector.Name(), "scope_id"))
	} else {
		dupQ = dupQ.Where("scope_id = ?", target.ScopeID)
	}
	if err := dupQ.Count(&dup).Error; err == nil && dup > 0 {
		return fmt.Errorf("target domain %q already exists for scope %s/%s", target.Domain, target.ScopeType, target.ScopeID)
	}
	target.HostRole = NormalizeHostRole(target.HostRole)
	if strings.TrimSpace(target.PlatformName) == "" {
		target.PlatformName = target.Domain
	}
	if target.ID == "" {
		target.ID = "tgt-" + uuid.New().String()[:8]
	}
	parentMonitored := true
	parentBlockSite := false
	parentAppsMonitor := false
	parentBlockApp := false
	parentAskMon, parentBlockAsk := false, false
	target.ParentID = strings.TrimSpace(target.ParentID)
	if target.ParentID != "" {
		if target.ParentID == target.ID {
			target.ParentID = ""
		} else {
			var parent BrowserTargetWebsite
			if err := db.WithContext(ctx).Where("id = ?", target.ParentID).First(&parent).Error; err != nil {
				target.ParentID = ""
			} else if strings.TrimSpace(parent.ParentID) != "" {
				target.ParentID = parent.ParentID
				parentMonitored = parent.Monitored
				parentBlockSite = parent.BlockSite
				parentAppsMonitor = parent.AppsMonitorEnabled
				parentBlockApp = parent.BlockApp
				parentAskMon, parentBlockAsk = parent.AskMonitorEnabled, parent.BlockAsk
			} else {
				target.ParentID = parent.ID
				parentMonitored = parent.Monitored
				parentBlockSite = parent.BlockSite
				parentAppsMonitor = parent.AppsMonitorEnabled
				parentBlockApp = parent.BlockApp
				parentAskMon, parentBlockAsk = parent.AskMonitorEnabled, parent.BlockAsk
			}
		}
	}
	if target.ParentID != "" {
		target.Monitored = parentMonitored
		target.AppsMonitorEnabled = parentAppsMonitor
		target.BlockApp = parentBlockApp
		target.AskMonitorEnabled, target.BlockAsk = parentAskMon, parentBlockAsk
		if parentBlockSite {
			target.BlockSite = true
		}
	} else {
		// Preserve caller flags (Target Apps enable path sends monitored=false + apps_monitor_enabled=true).
		// Default brand-new website rows to monitored when neither apps nor explicit pause was requested.
		if !target.AppsMonitorEnabled && !target.BlockSite && !target.BlockApp && !target.AskMonitorEnabled && !target.BlockAsk && target.Status != "PAUSED" {
			target.Monitored = true
		}
	}
	if target.BlockSite {
		target.Status = "BLOCKED"
	} else if !target.Monitored {
		target.Status = "PAUSED"
	} else {
		target.Status = "MONITORED"
	}
	target.CreatedAt = time.Now()
	if err := db.WithContext(ctx).Create(target).Error; err != nil {
		return err
	}
	m.invalidateTargetsCache()
	return nil
}

func coerceJSONBool(v any) (bool, bool) {
	switch t := v.(type) {
	case bool:
		return t, true
	case float64:
		return t != 0, true
	case float32:
		return t != 0, true
	case int:
		return t != 0, true
	case int64:
		return t != 0, true
	case string:
		s := strings.TrimSpace(strings.ToLower(t))
		if s == "true" || s == "1" || s == "yes" || s == "on" {
			return true, true
		}
		if s == "false" || s == "0" || s == "no" || s == "off" {
			return false, true
		}
	}
	return false, false
}

func (m *BrowserAIManager) UpdateTarget(ctx context.Context, id string, updates map[string]any) error {
	db := m.GetDB()
	if db == nil {
		return fmt.Errorf("database not initialized")
	}
	// Apps Monitor (and future target flags): ensure column exists on Postgres + Oracle
	// before writing, so Enable never snaps back Off after refetch.
	_, hasApps := updates["apps_monitor_enabled"]
	_, hasBlockApp := updates["block_app"]
	_, hasAsk := updates["ask_monitor_enabled"]
	_, hasBlockAsk := updates["block_ask"]
	if hasApps || hasBlockApp || hasAsk || hasBlockAsk {
		m.ensureBrowserTargetColumns(ctx)
	}
	if raw, ok := updates["domain"]; ok {
		if s, ok := raw.(string); ok {
			d := NormalizeDomain(s)
			if d == "" {
				return fmt.Errorf("invalid target domain")
			}
			updates["domain"] = d
		}
	}
	if raw, ok := updates["host_role"]; ok {
		if s, ok := raw.(string); ok {
			updates["host_role"] = NormalizeHostRole(s)
		}
	}
	allowed := map[string]bool{
		"domain":               true,
		"platform_name":        true,
		"monitored":            true,
		"block_site":           true,
		"apps_monitor_enabled": true,
		"block_app":            true,
		"ask_monitor_enabled":  true,
		"block_ask":            true,
		"status":               true,
		"reply_bot_enabled":    true,
		"reply_bot_provider":   true,
		"reply_bot_model":      true,
		"reply_bot_mode":       true,
		"parent_id":            true,
		"host_role":            true,
		"scope_type":           true,
		"scope_id":             true,
		"scope_label":          true,
	}
	filtered := map[string]any{}
	for k, v := range updates {
		if !allowed[k] {
			continue
		}
		// JSON → map[string]any can arrive as bool OR 0/1 float; normalize so Enable/Disable always sticks in DB.
		switch k {
		case "monitored", "block_site", "apps_monitor_enabled", "block_app", "ask_monitor_enabled", "block_ask", "reply_bot_enabled":
			if b, ok := coerceJSONBool(v); ok {
				filtered[k] = b
				continue
			}
		}
		filtered[k] = v
	}
	if _, hasT := filtered["scope_type"]; hasT || filtered["scope_id"] != nil {
		rawT := fmt.Sprint(filtered["scope_type"])
		rawID := fmt.Sprint(filtered["scope_id"])
		if err := ValidateGovernanceScope(rawT, rawID); err != nil {
			return err
		}
		st, sid := NormalizeGovernanceScope(rawT, rawID)
		filtered["scope_type"] = st
		filtered["scope_id"] = sid
		if st == ScopeCommon {
			filtered["scope_label"] = "Common"
		} else if lbl, _ := filtered["scope_label"].(string); strings.TrimSpace(lbl) == "" {
			filtered["scope_label"] = sid
		}
	}
	if len(filtered) == 0 {
		return nil
	}
	if rawParent, ok := filtered["parent_id"].(string); ok {
		pid := strings.TrimSpace(rawParent)
		if pid == "" || pid == id {
			delete(filtered, "parent_id")
		} else {
			var parent BrowserTargetWebsite
			if err := db.WithContext(ctx).Where("id = ?", pid).First(&parent).Error; err != nil {
				delete(filtered, "parent_id")
			} else if strings.TrimSpace(parent.ParentID) != "" {
				filtered["parent_id"] = parent.ParentID
			} else {
				filtered["parent_id"] = parent.ID
			}
		}
		if len(filtered) == 0 {
			return nil
		}
	}
	// Keep status aligned with block_site when that flag is updated alone.
	if bs, ok := filtered["block_site"].(bool); ok {
		if _, hasStatus := filtered["status"]; !hasStatus {
			if bs {
				filtered["status"] = "BLOCKED"
			} else if mon, ok := filtered["monitored"].(bool); ok && !mon {
				filtered["status"] = "PAUSED"
			} else {
				filtered["status"] = "MONITORED"
			}
		}
	}
	if err := db.WithContext(ctx).Model(&BrowserTargetWebsite{}).Where("id = ?", id).Updates(filtered).Error; err != nil {
		return err
	}
	child := map[string]any{}
	if mon, ok := filtered["monitored"].(bool); ok {
		child["monitored"] = mon
		if st, ok := filtered["status"].(string); ok && st != "" {
			child["status"] = st
		} else if mon {
			child["status"] = "MONITORED"
		} else {
			child["status"] = "PAUSED"
		}
	}
	if bs, ok := filtered["block_site"].(bool); ok {
		child["block_site"] = bs
		if bs {
			child["status"] = "BLOCKED"
		} else if _, hasStatus := child["status"]; !hasStatus {
			// Turning Block off must clear stale BLOCKED status on children.
			child["status"] = "MONITORED"
		} else if st, _ := child["status"].(string); strings.EqualFold(st, "BLOCKED") {
			if mon, ok := child["monitored"].(bool); ok && !mon {
				child["status"] = "PAUSED"
			} else {
				child["status"] = "MONITORED"
			}
		}
	}
	if am, ok := filtered["apps_monitor_enabled"].(bool); ok {
		child["apps_monitor_enabled"] = am
	}
	for _, k := range []string{"block_app", "ask_monitor_enabled", "block_ask"} {
		if v, ok := filtered[k].(bool); ok {
			child[k] = v
		}
	}
	if len(child) > 0 {
		_ = db.WithContext(ctx).Model(&BrowserTargetWebsite{}).Where("parent_id = ?", id).Updates(child).Error
	}
	m.invalidateTargetsCache()
	return nil
}

func (m *BrowserAIManager) DeleteTarget(ctx context.Context, id string) error {
	db := m.GetDB()
	if db == nil {
		return fmt.Errorf("database not initialized")
	}
	if err := db.WithContext(ctx).Where("id = ? OR parent_id = ?", id, id).Delete(&BrowserTargetWebsite{}).Error; err != nil {
		return err
	}
	m.invalidateTargetsCache()
	return nil
}

// NormalizeHostRole keeps only supported admin labels.
func NormalizeHostRole(raw string) string {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "ui", "main", "main_ui":
		return "ui"
	case "chat", "chat_domain":
		return "chat"
	case "file", "file_domain", "upload":
		return "file"
	default:
		return ""
	}
}

var (
	emailRegexMask = regexp.MustCompile(`^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$`)
	panRegexMask   = regexp.MustCompile(`^[A-Za-z]{5}[0-9]{4}[A-Za-z]$`)
)

// MaskSensitiveValue formats sensitive matched text (Aadhaar, cards, phone, email, etc.)
// with partial masking instead of replacing the entire text with [REDACTED].
// E.g. Aadhaar: "4573 4747 4637" -> "4573 47XX XXXX"
func MaskSensitiveValue(val string) string {
	if val == "" {
		return val
	}

	// 1. Email check
	if strings.Contains(val, "@") && emailRegexMask.MatchString(val) {
		parts := strings.SplitN(val, "@", 2)
		user, domain := parts[0], parts[1]
		var maskedUser string
		if len(user) <= 2 {
			maskedUser = string(user[0]) + strings.Repeat("*", len(user)-1)
		} else {
			maskedUser = string(user[0]) + strings.Repeat("*", len(user)-2) + string(user[len(user)-1])
		}
		return maskedUser + "@" + domain
	}

	// 2. PAN Card (5 letters + 4 digits + 1 letter)
	if panRegexMask.MatchString(val) {
		return val[:5] + "XXXX" + val[9:]
	}

	// Count digits
	dCount := 0
	for _, r := range val {
		if unicode.IsDigit(r) {
			dCount++
		}
	}

	if dCount >= 4 {
		visibleFromStart := (dCount + 1) / 2
		visibleFromEnd := 0

		if dCount == 12 { // Aadhaar: 12 digits -> keep first 6 digits, mask remaining 6 with 'X'
			visibleFromStart = 6
			visibleFromEnd = 0
		} else if dCount >= 13 && dCount <= 19 { // Credit Cards: keep first 6 and last 4
			visibleFromStart = 6
			visibleFromEnd = 4
		} else if dCount == 10 { // Phone: keep first 5
			visibleFromStart = 5
			visibleFromEnd = 0
		} else if dCount == 9 { // SSN: keep first 3
			visibleFromStart = 3
			visibleFromEnd = 0
		}

		var sb strings.Builder
		dIdx := 0
		for _, r := range val {
			if unicode.IsDigit(r) {
				if dIdx < visibleFromStart {
					sb.WriteRune(r)
				} else if dIdx >= (dCount - visibleFromEnd) {
					sb.WriteRune(r)
				} else {
					sb.WriteRune('X')
				}
				dIdx++
			} else {
				sb.WriteRune(r)
			}
		}
		return sb.String()
	}

	hasAlpha := false
	for _, r := range val {
		if unicode.IsLetter(r) {
			hasAlpha = true
			break
		}
	}

	if dCount > 0 && !hasAlpha {
		var sb strings.Builder
		for _, r := range val {
			if unicode.IsDigit(r) {
				sb.WriteRune('X')
			} else {
				sb.WriteRune(r)
			}
		}
		return sb.String()
	}

	// Generic text/words: keep first char, mask rest with 'X', preserve separators
	var sb strings.Builder
	firstSeen := false
	for _, r := range val {
		if unicode.IsLetter(r) || unicode.IsDigit(r) {
			if !firstSeen {
				sb.WriteRune(r)
				firstSeen = true
			} else {
				sb.WriteRune('X')
			}
		} else {
			sb.WriteRune(r)
		}
	}
	return sb.String()
}

// promptDedupFingerprint collapses digit runs and X/* mask runs so a redacted
// sibling ("613XXX") matches the original ("613002") for single-log merge.
var promptDedupMaskRun = regexp.MustCompile(`(?i)[0-9x*]{2,}`)

func promptDedupFingerprint(s string) string {
	s = strings.ToLower(strings.Join(strings.Fields(strings.TrimSpace(s)), " "))
	if s == "" {
		return ""
	}
	return promptDedupMaskRun.ReplaceAllString(s, "#")
}

func promptLooksMasked(s string) bool {
	upper := strings.ToUpper(s)
	if strings.Contains(upper, "[REDACTED]") {
		return true
	}
	xRuns := 0
	for _, r := range upper {
		if r == 'X' || r == '*' {
			xRuns++
		}
	}
	return xRuns >= 3
}

func preferFullPrompt(a, b string) string {
	a, b = strings.TrimSpace(a), strings.TrimSpace(b)
	if a == "" {
		return b
	}
	if b == "" {
		return a
	}
	aMasked, bMasked := promptLooksMasked(a), promptLooksMasked(b)
	if aMasked && !bMasked {
		return b
	}
	if bMasked && !aMasked {
		return a
	}
	// Prefer the version with more digits (usually the unmasked original).
	digitCount := func(s string) int {
		n := 0
		for _, r := range s {
			if unicode.IsDigit(r) {
				n++
			}
		}
		return n
	}
	if digitCount(b) > digitCount(a) {
		return b
	}
	if len(b) > len(a) {
		return b
	}
	return a
}

func actionSeverityRank(action string) int {
	switch strings.ToLower(strings.TrimSpace(action)) {
	case "blocked", "verification failed":
		return 4
	case "redacted", "redact":
		return 3
	case "warned", "warn":
		return 2
	case "allowed":
		return 1
	default:
		return 0
	}
}

func (m *BrowserAIManager) InterceptPrompt(ctx context.Context, platform, promptFull, clientIP string, metadata map[string]any) (*BrowserAILog, string, error) {

	db := m.GetDB()
	if db == nil {
		return nil, "", fmt.Errorf("database connection not available")
	}
	if metadata == nil {
		metadata = map[string]any{}
	}

	// Prompt Logs always keep the original text. Masked/redacted forms are for site send only.
	if metadata != nil {
		if orig, ok := metadata["original_prompt"].(string); ok && strings.TrimSpace(orig) != "" {
			promptFull = preferFullPrompt(promptFull, SanitizeDBString(orig))
		}
	}

	trimmedPrompt := strings.TrimSpace(promptFull)
	lowTrimmed := strings.ToLower(trimmedPrompt)
	isUpload := strings.HasPrefix(trimmedPrompt, "[FILE UPLOAD]") ||
		strings.HasPrefix(trimmedPrompt, "[VOICE UPLOAD]") ||
		strings.HasPrefix(trimmedPrompt, "[SITE BLOCKED") ||
		strings.HasPrefix(trimmedPrompt, "--copy paste") ||
		strings.HasPrefix(trimmedPrompt, "--drag drop") ||
		strings.HasPrefix(trimmedPrompt, "--download") ||
		strings.HasPrefix(trimmedPrompt, "--screenshot") ||
		strings.HasPrefix(trimmedPrompt, "[CLIPBOARD") ||
		strings.HasPrefix(trimmedPrompt, "[DRAG") ||
		strings.HasPrefix(trimmedPrompt, "[DOWNLOAD") ||
		strings.HasPrefix(trimmedPrompt, "[SCREENSHOT") ||
		strings.HasPrefix(trimmedPrompt, "[SCREEN CAPTURE")
	// A file the Guard captured is never "noise", whatever its name or the upload URL looks like:
	// "app_name.txt" or "Intel(R) spec.pdf" used to be dropped by the typed-prompt filters below.
	if scanned, _ := metadata["upload_scan"].(bool); scanned {
		if name, _ := metadata["file_name"].(string); strings.TrimSpace(name) != "" {
			isUpload = true
		}
	}

	// Never persist internal loopback, private networks, or internal portal traffic as Browser AI Prompt Logs
	metaDom := ""
	metaURL := ""
	if metadata != nil {
		if d, ok := metadata["domain"].(string); ok {
			metaDom = strings.ToLower(strings.TrimSpace(d))
		}
		if u, ok := metadata["url"].(string); ok {
			metaURL = strings.ToLower(strings.TrimSpace(u))
		}
	}
	if strings.EqualFold(platform, "localhost") ||
		m.ShouldSkipInternalTraffic(ctx, platform, metaDom, metaURL) ||
		strings.Contains(metaURL, "localhost:") || strings.Contains(metaURL, "127.0.0.1:") ||
		strings.Contains(metaURL, "/workspace/") {
		return &BrowserAILog{
			ID:                uuid.New().String(),
			Timestamp:         time.Now(),
			Platform:          platform,
			UserPromptPreview: "",
			UserPromptFull:    "",
			EstTokens:         0,
			ClientIP:          clientIP,
			Status:            "Skipped (internal portal/traffic)",
			Action:            "Allowed",
			RiskScore:         0,
			PredictiveRisk:    "LOW",
			PredictedCategory: "SAFE",
			CreatedAt:         time.Now(),
		}, "", nil
	}

	if !isUpload && (strings.Contains(metaURL, "/uc/") || strings.Contains(metaURL, "/lat/") || strings.Contains(metaURL, "/telemetry") || strings.Contains(metaURL, "/beacon") || strings.Contains(metaURL, "/analytics") || strings.Contains(metaURL, "/ces/")) {
		return &BrowserAILog{
			ID:                uuid.New().String(),
			Timestamp:         time.Now(),
			Platform:          platform,
			UserPromptPreview: "",
			UserPromptFull:    "",
			EstTokens:         0,
			ClientIP:          clientIP,
			Status:            "Skipped (telemetry)",
			Action:            "Allowed",
			RiskScore:         0,
			PredictiveRisk:    "LOW",
			PredictedCategory: "SAFE",
			CreatedAt:         time.Now(),
		}, "", nil
	}

	if !isUpload {

		// A send ID means a person pressed Send: "what is app_name" is a question, not telemetry.
		realSend := promptLogSendID(metadata) != ""
		if trimmedPrompt == "" || (!realSend && (lowTrimmed == "ping" || lowTrimmed == "pong" || lowTrimmed == "heartbeat" || strings.HasPrefix(lowTrimmed, "count=") || IsNonPromptWireRequest(promptFull))) {
			return &BrowserAILog{
				ID:                uuid.New().String(),
				Timestamp:         time.Now(),
				Platform:          platform,
				UserPromptPreview: "",
				UserPromptFull:    "",
				EstTokens:         0,
				ClientIP:          clientIP,
				Status:            "Skipped (internal wire request)",
				Action:            "Allowed",
				RiskScore:         0,
				PredictiveRisk:    "LOW",
				PredictedCategory: "SAFE",
				CreatedAt:         time.Now(),
			}, "", nil
		}
	}

	// Do not persist Cursor/IDE binary decode fragments as Prompt Logs.
	if looksLikeBinaryOrWireGarbage(promptFull) && !isUpload {
		return &BrowserAILog{
			ID:                uuid.New().String(),
			Timestamp:         time.Now(),
			Platform:          platform,
			UserPromptPreview: "",
			UserPromptFull:    "",
			EstTokens:         0,
			ClientIP:          clientIP,
			Status:            "Skipped (opaque wire)",
			Action:            "Allowed",
			RiskScore:         0,
			PredictiveRisk:    "LOW",
			PredictedCategory: "SAFE",
			CreatedAt:         time.Now(),
		}, "", nil
	}

	estTokens := CountAccurateTokens(promptFull)
	if metadata != nil {
		if ext, ok := metadata["extracted_text"].(string); ok && strings.TrimSpace(ext) != "" {
			estTokens += CountAccurateTokens(strings.TrimSpace(ext))
		}
	}

	preview := SafePromptPreview(promptFull, 100)

	rules := m.cachedActiveRules(ctx)

	action := "Allowed"
	status := "Allowed"
	ruleTriggered := ""
	matchedWarning := ""
	riskScore := 10
	predictiveRisk := "LOW"
	predictedCategory := "SAFE"

	isBlockedVal := false
	if b, ok := metadata["is_blocked"].(bool); ok {
		isBlockedVal = b
	} else if s, ok := metadata["is_blocked"].(string); ok {
		isBlockedVal = strings.EqualFold(s, "true") || s == "1"
	}

	// Sibling file blocked the Send — this file was clean but never delivered.
	// Held ≠ Warned: no WARN rule match, so do not fake Warned / warn KPIs.
	heldNotSent := false
	if b, ok := metadata["multi_file_send_blocked"].(bool); ok && b && !isBlockedVal {
		heldNotSent = true
	}
	if actMeta, ok := metadata["action"].(string); ok && strings.EqualFold(strings.TrimSpace(actMeta), "Held") && !isBlockedVal {
		heldNotSent = true
	}
	if actMeta, ok := metadata["scan_guard_action"].(string); ok && strings.EqualFold(strings.TrimSpace(actMeta), "Held") && !isBlockedVal {
		heldNotSent = true
	}
	if st, ok := metadata["status"].(string); ok && strings.Contains(strings.ToLower(st), "held") && !isBlockedVal {
		heldNotSent = true
	}
	if heldNotSent {
		action = "Held"
		if st, ok := metadata["status"].(string); ok && strings.TrimSpace(st) != "" {
			status = strings.TrimSpace(st)
		} else {
			status = "Allowed (held - not sent)"
		}
		riskScore = 35
		predictiveRisk = "LOW"
		predictedCategory = "FILE_HELD_FULL_STOP"
	}

	if isBlockedVal {
		action = "Blocked"
		if blockedReason, ok := metadata["blocked_reason"].(string); ok && blockedReason != "" {
			status = fmt.Sprintf("Blocked (%s)", blockedReason)
			ruleTriggered = blockedReason
			if strings.EqualFold(strings.TrimSpace(blockedReason), "Block Entire Website") {
				predictedCategory = "SITE_BLOCK"
			} else if strings.Contains(strings.ToLower(blockedReason), "clipboard") || strings.Contains(strings.ToLower(promptFull), "--copy paste") {
				predictedCategory = "CLIPBOARD_GOVERNANCE"
			} else if strings.Contains(strings.ToLower(blockedReason), "drag") || strings.Contains(strings.ToLower(promptFull), "--drag drop") || strings.Contains(strings.ToLower(promptFull), "[drag") {
				predictedCategory = "DRAG_DROP_GOVERNANCE"
			} else if strings.Contains(strings.ToLower(blockedReason), "download") || strings.Contains(strings.ToLower(promptFull), "--download") || strings.Contains(strings.ToLower(promptFull), "[download") {
				predictedCategory = "DOWNLOAD_GOVERNANCE"
			} else if strings.Contains(strings.ToLower(blockedReason), "screenshot") || strings.Contains(strings.ToLower(blockedReason), "screen capture") || strings.Contains(strings.ToLower(promptFull), "--screenshot") || strings.Contains(strings.ToLower(promptFull), "[screenshot") || strings.Contains(strings.ToLower(promptFull), "[screen capture") {
				predictedCategory = "SCREENSHOT_RESTRICTION"
			} else if strings.Contains(strings.ToLower(blockedReason), "corporate") || strings.Contains(strings.ToLower(blockedReason), "domain validation") || strings.Contains(strings.ToLower(promptFull), "--corporate account") || strings.Contains(strings.ToLower(promptFull), "[unauthorized domain]") {
				predictedCategory = "CORPORATE_POLICY"
			}
		} else if statusStr, ok := metadata["status"].(string); ok && statusStr != "" {
			status = statusStr
		} else {
			status = "Blocked (Security Violation)"
		}
		riskScore = 95
		predictiveRisk = "CRITICAL"
		if predictedCategory == "SAFE" {
			predictedCategory = "SECURITY_POLICY_VIOLATION"
		}
	} else if strings.Contains(strings.ToLower(promptFull), "--copy paste") || strings.Contains(strings.ToLower(promptFull), "[clipboard") {
		predictedCategory = "CLIPBOARD_GOVERNANCE"
		if riskScore < 60 {
			riskScore = 60
			predictiveRisk = "MEDIUM"
		}
	} else if strings.Contains(strings.ToLower(promptFull), "--drag drop") || strings.Contains(strings.ToLower(promptFull), "[drag") {
		predictedCategory = "DRAG_DROP_GOVERNANCE"
		if riskScore < 60 {
			riskScore = 60
			predictiveRisk = "MEDIUM"
		}
	} else if strings.Contains(strings.ToLower(promptFull), "--download") || strings.Contains(strings.ToLower(promptFull), "[download") {
		predictedCategory = "DOWNLOAD_GOVERNANCE"
		if riskScore < 60 {
			riskScore = 60
			predictiveRisk = "MEDIUM"
		}
	} else if strings.Contains(strings.ToLower(promptFull), "--screenshot") || strings.Contains(strings.ToLower(promptFull), "[screenshot") || strings.Contains(strings.ToLower(promptFull), "[screen capture") {
		predictedCategory = "SCREENSHOT_RESTRICTION"
		if riskScore < 60 {
			riskScore = 60
			predictiveRisk = "MEDIUM"
		}
	}

	// Guard dropped a file on Send because of a REDACT rule: it was NOT sent (is_blocked),
	// but the Prompt Log must say "Redacted", not "Blocked".
	if isBlockedVal {
		if a, ok := metadata["action"].(string); ok && strings.EqualFold(strings.TrimSpace(a), "Redacted") {
			action = "Redacted"
			status = "Redacted - not sent"
			if br, ok := metadata["blocked_reason"].(string); ok && strings.TrimSpace(br) != "" {
				status = fmt.Sprintf("Redacted - not sent (%s)", br)
			}
			riskScore = 60
			predictiveRisk = "MEDIUM"
			predictedCategory = "CONFIDENTIAL_DATA_REDACTED"
		} else if a, ok := metadata["action"].(string); ok && strings.EqualFold(strings.TrimSpace(a), "Verification Failed") {
			action = "Verification Failed"
			status = "Verification Failed"
			if br, ok := metadata["blocked_reason"].(string); ok && strings.TrimSpace(br) != "" {
				status = fmt.Sprintf("Verification Failed (%s)", strings.TrimSpace(br))
			}
			predictedCategory = "FILE_VERIFICATION_FAILED"
		}
	}

	if estTokens > 500 {
		riskScore += 15
	}

	agentIDForScope, _ := metadata["agent_id"].(string)
	rules = m.GuardRulesInScope(ctx, rules, agentIDForScope)

	// Proxy already decided Blocked (upload / site lock) — do not let a REDACT rule downgrade it.
	// Held (sibling full-stop) verdict is also final — do not re-scan extract into Blocked.
	alreadyBlocked := action == "Blocked" || action == "Verification Failed"
	alreadyHeld := heldNotSent && action == "Held"
	uploadScan := false
	if v, ok := metadata["upload_scan"].(bool); ok && v {
		uploadScan = true
	}
	if strings.HasPrefix(strings.TrimSpace(promptFull), "[FILE UPLOAD]") ||
		strings.HasPrefix(strings.TrimSpace(promptFull), "[VOICE UPLOAD]") {
		uploadScan = true
	}
	regexScanText := promptFull
	if uploadScan {
		ext := ""
		if v, ok := metadata["extracted_text"].(string); ok && strings.TrimSpace(v) != "" {
			ext = strings.TrimSpace(v)
		}
		userCap := ""
		if capVal, ok := metadata["user_caption"].(string); ok && strings.TrimSpace(capVal) != "" {
			userCap = strings.TrimSpace(capVal)
		}
		extractedPrompt := promptFull
		if idx := strings.Index(promptFull, " -- "); idx != -1 {
			extractedPrompt = strings.TrimSpace(promptFull[idx+4:])
		}
		var parts []string
		if strings.TrimSpace(promptFull) != "" {
			parts = append(parts, promptFull)
		}
		if userCap != "" && userCap != promptFull {
			parts = append(parts, userCap)
		}
		if extractedPrompt != "" && extractedPrompt != promptFull {
			parts = append(parts, extractedPrompt)
		}
		if ext != "" {
			parts = append(parts, ext)
		}
		regexScanText = strings.Join(parts, "\n")
	}

	// If agent already blocked but did not store matched words, recover them for View.
	if alreadyBlocked && metadata != nil {
		if _, has := metadata["rule_matched_words"]; !has {
			if _, has2 := metadata["matched_words"]; !has2 {
				hint := strings.TrimSpace(ruleTriggered)
				if hint == "" {
					if br, ok := metadata["blocked_reason"].(string); ok {
						hint = strings.TrimSpace(br)
					}
				}
				if hint == "" {
					if r, ok := metadata["rule"].(string); ok {
						hint = strings.TrimSpace(r)
					}
				}
				for _, rule := range rules {
					if strings.ToLower(rule.RuleType) == "ai_bot" || rule.Pattern == "" {
						continue
					}
					if hint != "" && !strings.EqualFold(strings.TrimSpace(rule.Name), hint) {
						continue
					}
					re, err := CompileGuardRegex(rule.Pattern)
					if err != nil {
						continue
					}
					words := collectGuardMatchWords(re, regexScanText, 20)
					if len(words) == 0 {
						continue
					}
					metadata["matched_words"] = words
					metadata["rule_matched_words"] = strings.Join(words, ", ")
					if ruleTriggered == "" {
						ruleTriggered = rule.Name
					}
					break
				}
			}
		}
	}

	for _, rule := range rules {
		if alreadyBlocked || alreadyHeld {
			break
		}
		if uploadScan && regexScanText == "" {
			break
		}
		if strings.ToLower(rule.RuleType) == "ai_bot" || rule.Pattern == "" {
			continue
		}
		re, err := CompileGuardRegex(rule.Pattern)
		if err != nil || !re.MatchString(regexScanText) {
			continue
		}
		ruleTriggered = rule.Name
		matchedWarning = strings.TrimSpace(rule.WarningMessage)
		if words := collectGuardMatchWords(re, regexScanText, 20); len(words) > 0 && metadata != nil {
			metadata["matched_words"] = words
			metadata["rule_matched_words"] = strings.Join(words, ", ")
		}
		ruleAction := NormalizeGuardRuleAction(rule.Action)
		sevScore, sevLabel := guardSeverityScore(rule.Severity)

		if ruleAction == "BLOCK" {
			action = "Blocked"
			status = fmt.Sprintf("Blocked (%s)", rule.Name)
			riskScore = sevScore
			if riskScore < 70 {
				riskScore = 85
			}
			predictiveRisk = sevLabel
			if predictiveRisk == "LOW" || predictiveRisk == "MEDIUM" {
				predictiveRisk = "HIGH"
			}
			predictedCategory = "SECURITY_POLICY_VIOLATION"
			break
		} else if ruleAction == "REDACT" {
			// Log keeps the real prompt; ChatGPT gets prompt + redact notice via forward_prompt on the API.
			action = "Redacted"
			status = fmt.Sprintf("Redacted (%s)", rule.Name)
			riskScore = sevScore
			if riskScore > 70 {
				riskScore = 60
			}
			if riskScore < 40 {
				riskScore = 45
			}
			predictiveRisk = "MEDIUM"
			if sevLabel == "CRITICAL" || sevLabel == "HIGH" {
				predictiveRisk = "HIGH"
			}
			predictedCategory = "CONFIDENTIAL_DATA_REDACTED"
			break
		} else if ruleAction == "WARN" {
			// Allow send; append warning notice only (no block, no redact label).
			action = "Warned"
			status = fmt.Sprintf("Warned (%s)", rule.Name)
			riskScore = sevScore
			if riskScore > 50 {
				riskScore = 40
			}
			if riskScore < 20 {
				riskScore = 25
			}
			predictiveRisk = "LOW"
			if sevLabel == "CRITICAL" || sevLabel == "HIGH" {
				predictiveRisk = "MEDIUM"
			}
			predictedCategory = "SUSPICIOUS_CONTENT"
			break
		}
	}

	// Redaction detection: pre-redacted by extension/proxy or marked as redacted
	isClientRedacted := false
	if actVal, ok := metadata["action"].(string); ok && (strings.EqualFold(actVal, "redacted") || strings.EqualFold(actVal, "redact")) {
		isClientRedacted = true
	}
	if bVal, ok := metadata["is_redacted"].(bool); ok && bVal {
		isClientRedacted = true
	}
	if strings.Contains(strings.ToUpper(promptFull), "[REDACTED]") || strings.Contains(strings.ToUpper(preview), "[REDACTED]") {
		isClientRedacted = true
	}

	if !alreadyBlocked && action != "Blocked" && action != "Verification Failed" && isClientRedacted {
		action = "Redacted"
		ruleName := ""
		if r, ok := metadata["rule"].(string); ok && strings.TrimSpace(r) != "" {
			ruleName = strings.TrimSpace(r)
		} else if r, ok := metadata["rule_name"].(string); ok && strings.TrimSpace(r) != "" {
			ruleName = strings.TrimSpace(r)
		} else if r, ok := metadata["scan_rule_triggered"].(string); ok && strings.TrimSpace(r) != "" {
			ruleName = strings.TrimSpace(r)
		} else if r, ok := metadata["blocked_reason"].(string); ok && strings.TrimSpace(r) != "" {
			ruleName = strings.TrimSpace(r)
		}
		if ruleName != "" {
			ruleTriggered = ruleName
			status = fmt.Sprintf("Redacted (%s)", ruleName)
		} else if ruleTriggered != "" {
			status = fmt.Sprintf("Redacted (%s)", ruleTriggered)
		} else {
			status = "Redacted (Confidential Data Pre-Redacted)"
		}
		if riskScore < 45 {
			riskScore = 50
		}
		predictiveRisk = "MEDIUM"
		predictedCategory = "CONFIDENTIAL_DATA_REDACTED"
	}

	// No built-in / hardcoded DLP patterns — only admin-added regex/bot rules above.

	if action == "Allowed" && ruleTriggered == "" && (status == "Allowed" || status == "") {
		status = "Allowed (no guard rule matched)"
		if !strings.HasSuffix(predictedCategory, "_GOVERNANCE") && predictedCategory != "SCREENSHOT_RESTRICTION" {
			predictedCategory = "SAFE"
		}
	}

	// Long unmatched prompts bump to MEDIUM; proxy blocks keep their CRITICAL label.
	if ruleTriggered == "" && action == "Allowed" && riskScore > 20 {
		predictiveRisk = "MEDIUM"
	}

	preview = SafePromptPreview(promptFull, 100)

	metaBytes, _ := json.Marshal(metadata)

	agentID := ""
	agentHostname := ""
	domain := ""
	if v, ok := metadata["agent_id"].(string); ok {
		agentID = strings.TrimSpace(v)
	}
	if v, ok := metadata["agent_hostname"].(string); ok {
		agentHostname = strings.TrimSpace(v)
	}
	if v, ok := metadata["domain"].(string); ok {
		domain = NormalizeDomain(v)
	}
	// Keep domain exactly as reported (NormalizeDomain only) — no hardcoded
	// sibling remaps (copilot→copilot.com, openai→chatgpt.com, etc.).
	// Platform label stays whatever the agent/extension sent.
	attachmentName := ""
	if v, ok := metadata["file_name"].(string); ok {
		attachmentName = strings.TrimSpace(v)
	}

	adDomain := ""
	adUpn := ""
	domainUser := ""
	if v, ok := metadata["ad_domain"].(string); ok {
		adDomain = strings.TrimSpace(v)
	}
	if v, ok := metadata["ad_upn"].(string); ok {
		adUpn = strings.TrimSpace(v)
	}
	if v, ok := metadata["domain_user"].(string); ok {
		domainUser = strings.TrimSpace(v)
	}
	if (adDomain == "" || adUpn == "" || domainUser == "") && agentID != "" {
		if cachedDomain, cachedUpn, cachedUser, ok := m.cachedAgentLogIdentity(ctx, agentID); ok {
			if adDomain == "" {
				adDomain = cachedDomain
			}
			if adUpn == "" {
				adUpn = cachedUpn
			}
			if domainUser == "" {
				domainUser = cachedUser
			}
		}
	}

	promptTokens := extractIntFromMeta(metadata, "prompt_tokens", "input_tokens")
	if promptTokens == 0 {
		promptTokens = estTokens
	}
	completionTokens := extractIntFromMeta(metadata, "completion_tokens", "output_tokens")
	totalTokens := extractIntFromMeta(metadata, "total_tokens")
	if totalTokens == 0 {
		totalTokens = promptTokens + completionTokens
	}
	audioDurationSec := extractFloatFromMeta(metadata, "audio_duration_sec", "duration", "total_seconds")
	if audioDurationSec == 0 {
		if durMs := extractFloatFromMeta(metadata, "duration_ms"); durMs > 0 {
			audioDurationSec = durMs / 1000.0
		}
	}
	cost := extractFloatFromMeta(metadata, "cost")
	if cost == 0 {
		cost = CalculateBrowserAICost(platform, domain, promptTokens, completionTokens, audioDurationSec)
	}

	canonicalPlatform := platform
	if strings.EqualFold(platform, "chatgpt") {
		canonicalPlatform = "ChatGPT"
	} else if strings.EqualFold(platform, "claude") {
		canonicalPlatform = "Claude"
	}

	cleanPromptFull := SanitizeDBString(promptFull)
	cleanPreview := SafePromptPreview(preview, 100)
	if action == "Redacted" {
		redactedText := promptFull
		for _, r := range rules {
			if NormalizeGuardRuleAction(r.Action) == "REDACT" && r.Pattern != "" {
				if re, err := CompileGuardRegex(r.Pattern); err == nil {
					redactedText = MaskGuardMatches(re, redactedText, MaskSensitiveValue)
				}
			}
		}
		if metadata == nil {
			metadata = make(map[string]any)
		}
		metadata["redacted_prompt"] = redactedText
		metadata["original_prompt"] = promptFull
		metaBytes, _ = json.Marshal(metadata)
		// Keep cleanPromptFull and cleanPreview as the original prompt so administrators see what was intercepted in Prompt Logs
	}
	cleanPlatform := SanitizeDBString(canonicalPlatform)
	cleanDomain := SanitizeDBString(domain)
	cleanClientIP := SanitizeDBString(clientIP)
	cleanAgentID := SanitizeDBString(agentID)
	cleanAgentHostname := SanitizeDBString(agentHostname)
	cleanADDomain := SanitizeDBString(adDomain)
	cleanADUpn := SanitizeDBString(adUpn)
	cleanDomainUser := SanitizeDBString(domainUser)
	cleanStatus := SanitizeDBString(status)
	cleanAction := SanitizeDBString(action)
	cleanRuleTriggered := SanitizeDBString(ruleTriggered)
	cleanAttachmentName := SanitizeDBString(attachmentName)
	cleanMeta := SanitizeDBString(string(metaBytes))

	// Caption-only follow-up of a file Send already logged as "filename -- caption".
	// A plain identical prompt is NOT collapsed here: a second user Send must get its own row.
	m.promptPersistMu.Lock()
	defer m.promptPersistMu.Unlock()
	if cleanAttachmentName == "" && !uploadScan && strings.TrimSpace(cleanPromptFull) != "" {
		cutoff := time.Now().Add(-1200 * time.Millisecond)
		caption := strings.TrimSpace(cleanPromptFull)
		for i := range m.recentPromptLogs {
			row := m.recentPromptLogs[i]
			if row.Timestamp.Before(cutoff) && row.CreatedAt.Before(cutoff) {
				continue
			}
			if row.Domain != cleanDomain && row.Platform != cleanPlatform {
				continue
			}
			if strings.HasSuffix(strings.TrimSpace(row.UserPromptFull), " -- "+caption) {
				cp := row
				return &cp, matchedWarning, nil
			}
		}
		// After the process has been up past the caption window, this process already
		// holds every file row written in the last 1.2s.
		if time.Since(m.recentPromptWarmAt) < 2*time.Second {
			var existingLog BrowserAILog
			captionPattern := "% -- " + caption
			if err := db.WithContext(ctx).Where(
				"timestamp >= ? AND (domain = ? OR platform = ?) AND user_prompt_full LIKE ?",
				cutoff, cleanDomain, cleanPlatform, captionPattern,
			).Order("timestamp DESC").First(&existingLog).Error; err == nil && existingLog.ID != "" {
				return &existingLog, matchedWarning, nil
			}
		}
	}

	logEntry := BrowserAILog{
		ID:                uuid.New().String(),
		Timestamp:         time.Now(),
		Platform:          cleanPlatform,
		Domain:            cleanDomain,
		UserPromptPreview: cleanPreview,
		UserPromptFull:    cleanPromptFull,
		EstTokens:         estTokens,
		PromptTokens:      promptTokens,
		CompletionTokens:  completionTokens,
		TotalTokens:       totalTokens,
		AudioDurationSec:  audioDurationSec,
		Cost:              cost,
		ClientIP:          cleanClientIP,
		AgentID:           cleanAgentID,
		AgentHostname:     cleanAgentHostname,
		ADDomain:          cleanADDomain,
		ADUpn:             cleanADUpn,
		DomainUser:        cleanDomainUser,
		Status:            cleanStatus,
		Action:            cleanAction,
		RuleTriggered:     cleanRuleTriggered,
		RiskScore:         riskScore,
		PredictiveRisk:    predictiveRisk,
		PredictedCategory: predictedCategory,
		AttachmentName:    cleanAttachmentName,
		Metadata:          cleanMeta,
		CreatedAt:         time.Now(),
	}

	// Deduplicate: If an identical prompt from the same agent/IP & platform was logged within the last 30 seconds,
	// merge/enrich it instead of creating a duplicate row.
	var existing BrowserAILog
	dbDialect := ""
	if db.Dialector != nil {
		dbDialect = dbdialect.NormalizeDialect(db.Dialector.Name())
	}
	// The browser extension (Enter/Send check) and the MitM proxy (real network
	// request) both log the same send, 1–5s apart. Look back 10s and merge only
	// across those two writers (or true retransmits within 1.5s) — a prompt the
	// employee really sends twice from the same writer still gets two rows.
	dedupDuration := promptDedupCrossWriterWindow
	isSiteBlockPrompt := strings.HasPrefix(trimmedPrompt, "[SITE BLOCKED")
	if isSiteBlockPrompt {
		dedupDuration = 15 * time.Minute
	}
	dedupCutoffUTC := time.Now().UTC().Add(-dedupDuration)
	dedupCutoffLocal := time.Now().Add(-dedupDuration)

	platName := cleanPlatform
	// Dedup by time + agent first. Platform/domain may differ between desktop EXE
	// (chatgpt.com / ChatGPT) and MitM API host (api.openai.com) — same fingerprint
	// from the same agent must still collapse to one Prompt Log row.

	dedupQuery := db.WithContext(ctx)

	if dbDialect == "postgres" {
		if isSiteBlockPrompt {
			dedupQuery = dedupQuery.Where("(created_at >= (NOW() - INTERVAL '15 minutes') OR created_at >= ? OR created_at >= ?)", dedupCutoffUTC, dedupCutoffLocal)
		} else {
			dedupQuery = dedupQuery.Where("(created_at >= (NOW() - INTERVAL '10 seconds') OR created_at >= ? OR created_at >= ?)", dedupCutoffUTC, dedupCutoffLocal)
		}
	} else {
		dedupQuery = dedupQuery.Where("(created_at >= ? OR created_at >= ?)", dedupCutoffUTC, dedupCutoffLocal)
	}

	// Soft platform preference when we have no agent identity — avoid merging
	// unrelated tenants. With agent_id/hostname, fingerprint match is enough.
	if cleanAgentHostname == "" && cleanAgentID == "" && platName != "" {
		dedupQuery = dedupQuery.Where(
			"(LOWER(platform) = LOWER(?) OR platform = ? OR LOWER(platform) LIKE ? OR LOWER(domain) LIKE ?)",
			platName, platName, "%"+strings.ToLower(platName)+"%", "%"+strings.ToLower(platName)+"%",
		)
	}

	trimmedLower := strings.ToLower(SanitizeDBString(trimmedPrompt))
	previewLower := strings.ToLower(cleanPreview)
	incomingFP := promptDedupFingerprint(cleanPromptFull)
	if incomingFP == "" {
		incomingFP = promptDedupFingerprint(trimmedPrompt)
	}

	if isSiteBlockPrompt {
		// Collapse any repeated site block events for this platform & client into one single entry
		dedupQuery = dedupQuery.Where(
			"(user_prompt_full LIKE '[SITE BLOCKED]%' OR user_prompt_preview LIKE '[SITE BLOCKED]%')",
		)
	} else if cleanAttachmentName != "" {
		// Exact name only: a "contains" match merged "1.png" into "11.png" and lost the file.
		dedupQuery = dedupQuery.Where(
			"(LOWER(TRIM(user_prompt_full)) = ? OR LOWER(TRIM(user_prompt_preview)) = ? OR LOWER(attachment_name) = ?)",
			trimmedLower, previewLower, strings.ToLower(cleanAttachmentName),
		)
	}
	// For normal prompts: do NOT filter by exact prompt text in SQL — redacted
	// siblings ("613XXX" vs "613002") must still collapse. Match fingerprint in Go.

	// Extension logs 127.0.0.1 and the EXE logs the machine address. Same prompt
	// must still collapse. Match the desktop name when we have it.
	if cleanAgentHostname != "" {
		dedupQuery = dedupQuery.Where("agent_hostname = ? OR agent_hostname = '' OR agent_hostname IS NULL", cleanAgentHostname)
	} else if cleanAgentID != "" {
		dedupQuery = dedupQuery.Where("agent_id = ? OR agent_id = '' OR agent_id IS NULL OR client_ip = ? OR client_ip IN ?", cleanAgentID, cleanClientIP, []string{"127.0.0.1", "::1"})
	} else if cleanClientIP != "" {
		dedupQuery = dedupQuery.Where("client_ip = ? OR client_ip IN ?", cleanClientIP, []string{"127.0.0.1", "::1"})
	}

	// A file row carries its own ID: the Guard posting it again (slow or restarted server)
	// updates that row. Only a marked re-post needs the database; everything else is in memory.
	fileRowID := fileRowIDFromMetadata(metadata)
	if fileRowID != "" {
		for i := range m.recentPromptLogs {
			if strings.Contains(m.recentPromptLogs[i].Metadata, fileRowID) {
				existing = m.recentPromptLogs[i]
				break
			}
		}
		if repost, _ := metadata["file_row_repost"].(bool); repost && existing.ID == "" {
			_ = db.WithContext(ctx).
				Where("created_at >= ? AND metadata LIKE ?", time.Now().Add(-fileRowRepostWindow), `%"file_row_id":"`+fileRowID+`"%`).
				Order("created_at DESC").First(&existing).Error
		}
	}

	recentCandidates := m.recentPromptCandidates(cleanAgentID, cleanAgentHostname, cleanClientIP, dedupDuration)
	if isSiteBlockPrompt || cleanAttachmentName != "" {
		filtered := recentCandidates[:0]
		attach := strings.ToLower(cleanAttachmentName)
		for _, row := range recentCandidates {
			if isSiteBlockPrompt {
				if strings.HasPrefix(row.UserPromptFull, "[SITE BLOCKED") || strings.HasPrefix(row.UserPromptPreview, "[SITE BLOCKED") {
					filtered = append(filtered, row)
				}
				continue
			}
			full := strings.ToLower(strings.TrimSpace(row.UserPromptFull))
			prev := strings.ToLower(strings.TrimSpace(row.UserPromptPreview))
			name := strings.ToLower(row.AttachmentName)
			if full == trimmedLower || prev == previewLower || name == attach {
				filtered = append(filtered, row)
			}
		}
		recentCandidates = filtered
	}
	// Site-block rows collapse for 15 minutes, and the first dedup window after
	// startup can still include rows written by the previous process.
	if isSiteBlockPrompt || time.Since(m.recentPromptWarmAt) < dedupDuration {
		var dbCandidates []BrowserAILog
		_ = dedupQuery.Order("created_at DESC").Limit(25).Find(&dbCandidates).Error
		seen := make(map[string]bool, len(recentCandidates))
		for _, row := range recentCandidates {
			seen[row.ID] = true
		}
		for _, row := range dbCandidates {
			if row.ID == "" || seen[row.ID] {
				continue
			}
			recentCandidates = append(recentCandidates, row)
		}
	}
	incomingSend := promptLogSendID(metadata)
	incomingWriter := promptLogWriter(metadata)
	var crossWriter *BrowserAILog
	if existing.ID != "" {
		recentCandidates = nil // found by its own ID
	}
	for i := range recentCandidates {
		cand := &recentCandidates[i]
		if cand.ID == "" {
			continue
		}
		matched := isSiteBlockPrompt || cleanAttachmentName != ""
		if !matched && incomingFP != "" {
			candFP := promptDedupFingerprint(cand.UserPromptFull)
			if candFP == "" {
				candFP = promptDedupFingerprint(cand.UserPromptPreview)
			}
			// Only collapse if one prompt is truly masked (e.g. "90805XXXXX" vs "9080578533")
			// If neither prompt is masked, different prompts (e.g. two different phone numbers or codes) MUST NOT collapse!
			oneIsMasked := promptLooksMasked(cand.UserPromptFull) || promptLooksMasked(cand.UserPromptPreview) ||
				promptLooksMasked(cleanPromptFull) || promptLooksMasked(trimmedPrompt)
			matched = oneIsMasked && candFP != "" && candFP == incomingFP
		}
		if !matched {
			rawTrimmed := strings.ToLower(strings.TrimSpace(trimmedPrompt))
			candFull := strings.ToLower(strings.TrimSpace(cand.UserPromptFull))
			candPrev := strings.ToLower(strings.TrimSpace(cand.UserPromptPreview))
			// Only exact prompt text match is considered an identical retry — NEVER use HasPrefix!
			matched = (candFull != "" && (candFull == trimmedLower || candFull == rawTrimmed)) ||
				(candPrev != "" && (candPrev == previewLower || candPrev == rawTrimmed))
		}
		if !matched {
			continue
		}
		// Before any send-ID rule: files of ONE Send share that ID and may share a name.
		if !isSiteBlockPrompt && cleanAttachmentName != "" && differentFileRows(cand, cleanPromptFull, fileRowID, incomingWriter) {
			continue
		}
		candSend := promptLogSendIDFromJSON(cand.Metadata)
		sameSend := incomingSend != "" && incomingSend == candSend
		candWriters := promptLogWritersFromJSON(cand.Metadata)
		if incomingSend != "" && candSend != "" && incomingSend != candSend {
			// Extension eval_id and proxy send_id differ for the SAME user Send.
			// Merge only across writers, and only onto the oldest row this writer
			// has not already reported. A new id from the same writer is a new Send.
			if isSiteBlockPrompt {
				existing = *cand
				break
			}
			if candWriters[incomingWriter] {
				continue
			}
			if crossWriter == nil || cand.CreatedAt.Before(crossWriter.CreatedAt) {
				cp := *cand
				crossWriter = &cp
			}
			continue
		}
		if !sameSend && !isSiteBlockPrompt && promptLogAge(cand.CreatedAt) > promptDedupSameWriterWindow &&
			candWriters[incomingWriter] {
			// This writer already reported that row → the employee really sent it again.
			continue
		}
		existing = *cand
		break
	}
	if existing.ID == "" && crossWriter != nil {
		existing = *crossWriter
	}

	if existing.ID != "" {
		updates := map[string]any{}
		if existing.DomainUser == "" && cleanDomainUser != "" {
			updates["domain_user"] = cleanDomainUser
		}
		if existing.ADDomain == "" && cleanADDomain != "" {
			updates["ad_domain"] = cleanADDomain
		}
		if existing.ADUpn == "" && cleanADUpn != "" {
			updates["ad_upn"] = cleanADUpn
		}
		if cleanDomain != "" && (existing.Domain == "" || strings.Contains(existing.Domain, "substrate.office") || strings.Contains(existing.Domain, "edgeservices") || strings.Contains(existing.Domain, "sydneyp")) {
			updates["domain"] = cleanDomain
		}
		if metaURL != "" {
			updates["metadata"] = cleanMeta
		}
		if existing.AttachmentName == "" && cleanAttachmentName != "" {
			updates["attachment_name"] = cleanAttachmentName
		}
		if existing.PromptTokens == 0 && promptTokens > 0 {
			updates["prompt_tokens"] = promptTokens
		}
		if existing.Cost == 0 && cost > 0 {
			updates["cost"] = cost
		}

		// One log only: keep the full original prompt + strongest action.
		// Redacted + Allowed siblings (masked XXX vs full digits) collapse here.
		mergedPrompt := preferFullPrompt(existing.UserPromptFull, cleanPromptFull)
		if orig, ok := metadata["original_prompt"].(string); ok && strings.TrimSpace(orig) != "" {
			mergedPrompt = preferFullPrompt(mergedPrompt, SanitizeDBString(orig))
		}
		if mergedPrompt != "" && mergedPrompt != existing.UserPromptFull {
			updates["user_prompt_full"] = mergedPrompt
			updates["user_prompt_preview"] = SafePromptPreview(mergedPrompt, 100)
			existing.UserPromptFull = mergedPrompt
			existing.UserPromptPreview = SafePromptPreview(mergedPrompt, 100)
		}

		if actionSeverityRank(cleanAction) > actionSeverityRank(existing.Action) {
			updates["action"] = cleanAction
			updates["status"] = cleanStatus
			updates["rule_triggered"] = cleanRuleTriggered
			updates["risk_score"] = riskScore
			updates["predictive_risk"] = predictiveRisk
			updates["predicted_category"] = predictedCategory
			existing.Action = cleanAction
			existing.Status = cleanStatus
			existing.RuleTriggered = cleanRuleTriggered
			existing.RiskScore = riskScore
			existing.PredictiveRisk = predictiveRisk
			existing.PredictedCategory = predictedCategory
		} else if strings.EqualFold(existing.Action, "Allowed") && (promptLooksMasked(existing.UserPromptFull) || promptLooksMasked(cleanPromptFull) || strings.EqualFold(cleanAction, "Redacted")) {
			// Masked "Allowed" row must become Redacted when its sibling is the redact event.
			updates["action"] = "Redacted"
			if cleanStatus != "" && !strings.HasPrefix(strings.ToLower(cleanStatus), "allowed") {
				updates["status"] = cleanStatus
				existing.Status = cleanStatus
			} else {
				updates["status"] = "Redacted (Confidential Data Pre-Redacted)"
				existing.Status = "Redacted (Confidential Data Pre-Redacted)"
			}
			if cleanRuleTriggered != "" {
				updates["rule_triggered"] = cleanRuleTriggered
				existing.RuleTriggered = cleanRuleTriggered
			}
			existing.Action = "Redacted"
		}

		// Remember every writer that reported this row, so a later real re-send from
		// either the extension or the proxy is a new row, not merged again.
		if !isSiteBlockPrompt {
			baseMeta := existing.Metadata
			if m, ok := updates["metadata"].(string); ok {
				baseMeta = m
			}
			if merged := promptLogAddWriter(baseMeta, existing.Metadata, promptLogWriter(metadata)); merged != "" {
				updates["metadata"] = merged
				existing.Metadata = merged
			}
		}

		if len(updates) > 0 {
			_ = db.WithContext(ctx).Model(&BrowserAILog{}).Where("id = ?", existing.ID).Updates(updates).Error
		}
		m.rememberRecentPromptLog(existing)
		m.publishPromptLogPage(existing, false)
		return &existing, matchedWarning, nil
	}

	if err := db.WithContext(ctx).Create(&logEntry).Error; err != nil {
		log.Printf("[BrowserAI] Database create failed: %v — attempting fallback insert with truncated secondary fields", err)
		logEntry.Status = SafePromptPreview(logEntry.Status, 200)
		logEntry.RuleTriggered = SafePromptPreview(logEntry.RuleTriggered, 200)
		logEntry.AttachmentName = SafePromptPreview(logEntry.AttachmentName, 200)
		logEntry.Platform = SafePromptPreview(logEntry.Platform, 80)
		logEntry.Domain = SafePromptPreview(logEntry.Domain, 120)
		logEntry.UserPromptPreview = SafePromptPreview(logEntry.UserPromptPreview, 90)
		if retryErr := db.WithContext(ctx).Create(&logEntry).Error; retryErr == nil {
			if domain != "" {
				_ = db.WithContext(ctx).Model(&BrowserTargetWebsite{}).Where("domain = ?", domain).UpdateColumn("intercepted_count", gorm.Expr("intercepted_count + 1")).Error
			}
			m.rememberRecentPromptLog(logEntry)
			m.publishPromptLogPage(logEntry, true)
			return &logEntry, matchedWarning, nil
		}
		return nil, "", err
	}

	if domain != "" {
		go func(domain string) {
			dbg := m.GetDB()
			if dbg == nil {
				return
			}
			_ = dbg.WithContext(context.Background()).Model(&BrowserTargetWebsite{}).Where("domain = ?", domain).UpdateColumn("intercepted_count", gorm.Expr("intercepted_count + 1")).Error
		}(domain)
	}

	m.rememberRecentPromptLog(logEntry)
	m.publishPromptLogPage(logEntry, true)
	return &logEntry, matchedWarning, nil
}

// UpdateLogAttachment links a stored upload file to an intercept log.
// When storedName is empty, only attachment_name / content_type are updated (permanent name).
func (m *BrowserAIManager) UpdateLogAttachment(ctx context.Context, logID, name, storedName, contentType string) error {
	return m.UpdateLogAttachmentMeta(ctx, logID, name, storedName, contentType, 0, "", nil)
}

// UpdateLogAttachmentMeta persists attachment index fields in Postgres (bytes stay on disk).
func (m *BrowserAIManager) UpdateLogAttachmentMeta(ctx context.Context, logID, name, storedName, contentType string, sizeBytes int64, relPath string, expiresAt *time.Time) error {
	db := m.GetDB()
	if db == nil || strings.TrimSpace(logID) == "" {
		return nil
	}
	updates := map[string]any{}
	if n := strings.TrimSpace(name); n != "" {
		updates["attachment_name"] = SafePromptPreview(n, 250)
	}
	if s := strings.TrimSpace(storedName); s != "" {
		updates["attachment_stored_name"] = SanitizeDBString(s)
	}
	if c := strings.TrimSpace(contentType); c != "" {
		updates["attachment_content_type"] = SafePromptPreview(c, 100)
	}
	if sizeBytes > 0 {
		updates["attachment_size_bytes"] = sizeBytes
	}
	if p := strings.TrimSpace(relPath); p != "" {
		updates["attachment_path"] = SanitizeDBString(p)
	}
	if expiresAt != nil {
		updates["attachment_expires_at"] = *expiresAt
	}
	if len(updates) == 0 {
		return nil
	}
	defer m.invalidateLogsPage() // the cached first page was taken before this write
	return db.WithContext(ctx).Model(&BrowserAILog{}).Where("id = ?", logID).Updates(updates).Error
}

// GetFleetConfig returns the singleton Guard fleet defaults (creates seed if missing).
func (m *BrowserAIManager) GetFleetConfig(ctx context.Context) (*BrowserGuardFleetConfig, error) {
	db := m.GetDB()
	if db == nil {
		return defaultFleetConfig(), nil
	}
	var row BrowserGuardFleetConfig
	err := db.WithContext(ctx).Where("id = ?", BrowserGuardFleetConfigID).First(&row).Error
	if err != nil {
		seed := defaultFleetConfig()
		_ = db.WithContext(ctx).Create(seed).Error
		return seed, nil
	}
	// .env is the source of truth: a row seeded under an older GATEWAY_PROXY_ADDR
	// (e.g. 18103) must not keep advertising that dead port after .env changes.
	if envAddr := defaultProxyAddrFromEnv(); envAddr != "" &&
		(row.DefaultProxyAddr != envAddr || row.PacAdvertiseAddr != envAddr) {
		row.DefaultProxyAddr = envAddr
		row.PacAdvertiseAddr = envAddr
		row.UpdatedAt = time.Now()
		_ = db.WithContext(ctx).Save(&row).Error
	}
	return &row, nil
}

// SaveFleetConfig upserts company Guard fleet defaults into Postgres.
func (m *BrowserAIManager) SaveFleetConfig(ctx context.Context, incoming *BrowserGuardFleetConfig) (*BrowserGuardFleetConfig, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	if incoming == nil {
		return nil, fmt.Errorf("fleet config is required")
	}
	now := time.Now()
	row := BrowserGuardFleetConfig{
		ID:               BrowserGuardFleetConfigID,
		DefaultProxyAddr: strings.TrimSpace(incoming.DefaultProxyAddr),
		PacAdvertiseAddr: strings.TrimSpace(incoming.PacAdvertiseAddr),
		ServerModePolicy: strings.TrimSpace(incoming.ServerModePolicy),
		ListenHostPolicy: strings.TrimSpace(incoming.ListenHostPolicy),
		PacSyncSeconds:   incoming.PacSyncSeconds,
		AgentTypeDefault: strings.TrimSpace(incoming.AgentTypeDefault),
		BackendURLHint:   strings.TrimSpace(incoming.BackendURLHint),
		Notes:            strings.TrimSpace(incoming.Notes),
		UpdatedAt:        now,
		UpdatedBy:        strings.TrimSpace(incoming.UpdatedBy),
	}
	if row.DefaultProxyAddr == "" {
		row.DefaultProxyAddr = defaultProxyAddrFromEnv()
	}
	if row.PacAdvertiseAddr == "" {
		row.PacAdvertiseAddr = row.DefaultProxyAddr
	}
	if row.ServerModePolicy == "" {
		row.ServerModePolicy = "endpoint_default"
	}
	if row.ListenHostPolicy == "" {
		row.ListenHostPolicy = "127.0.0.1"
	}
	if row.PacSyncSeconds <= 0 {
		row.PacSyncSeconds = 3
	}
	if row.PacSyncSeconds > 600 {
		row.PacSyncSeconds = 600
	}
	switch strings.ToLower(row.AgentTypeDefault) {
	case "network", "server":
		row.AgentTypeDefault = "network"
	default:
		row.AgentTypeDefault = "endpoint"
	}
	if err := db.WithContext(ctx).Save(&row).Error; err != nil {
		return nil, err
	}
	return &row, nil
}

func defaultFleetConfig() *BrowserGuardFleetConfig {
	return &BrowserGuardFleetConfig{
		ID:               BrowserGuardFleetConfigID,
		DefaultProxyAddr: defaultProxyAddrFromEnv(),
		PacAdvertiseAddr: defaultProxyAddrFromEnv(),
		ServerModePolicy: "endpoint_default",
		ListenHostPolicy: "127.0.0.1",
		PacSyncSeconds:   3,
		AgentTypeDefault: "endpoint",
		UpdatedAt:        time.Now(),
	}
}

// ClearLogAttachmentFile removes the temp disk pointer only — keeps attachment_name forever.
func (m *BrowserAIManager) ClearLogAttachmentFile(ctx context.Context, logID string) error {
	db := m.GetDB()
	if db == nil || strings.TrimSpace(logID) == "" {
		return nil
	}
	defer m.invalidateLogsPage() // the cached first page was taken before this write
	return db.WithContext(ctx).Model(&BrowserAILog{}).Where("id = ?", logID).Updates(map[string]any{
		"attachment_stored_name": "",
	}).Error
}

// ClearLogAttachmentFileByStoredName clears stored file refs that match a disk basename.
func (m *BrowserAIManager) ClearLogAttachmentFileByStoredName(ctx context.Context, storedName string) error {
	storedName = strings.TrimSpace(storedName)
	db := m.GetDB()
	if db == nil || storedName == "" {
		return nil
	}
	defer m.invalidateLogsPage() // the cached first page was taken before this write
	return db.WithContext(ctx).Model(&BrowserAILog{}).Where("attachment_stored_name = ?", storedName).Updates(map[string]any{
		"attachment_stored_name": "",
	}).Error
}

// GetLogByID returns one intercept log by id.
func (m *BrowserAIManager) GetLogByID(ctx context.Context, id string) (*BrowserAILog, error) {
	db := m.GetDB()
	if db == nil || strings.TrimSpace(id) == "" {
		return nil, fmt.Errorf("log not found")
	}
	var log BrowserAILog
	if err := db.WithContext(ctx).Where("id = ?", id).First(&log).Error; err != nil {
		return nil, err
	}
	return &log, nil
}

// extractIntFromMeta safely extracts an integer from metadata across multiple candidate keys.
func extractIntFromMeta(meta map[string]any, keys ...string) int {
	if meta == nil {
		return 0
	}
	for _, k := range keys {
		if v, ok := meta[k]; ok {
			switch n := v.(type) {
			case int:
				return n
			case int64:
				return int(n)
			case float64:
				return int(n)
			case string:
				var i int
				if _, err := fmt.Sscanf(strings.TrimSpace(n), "%d", &i); err == nil {
					return i
				}
			}
		}
	}
	return 0
}

// extractFloatFromMeta safely extracts a float64 from metadata across multiple candidate keys.
func extractFloatFromMeta(meta map[string]any, keys ...string) float64 {
	if meta == nil {
		return 0
	}
	for _, k := range keys {
		if v, ok := meta[k]; ok {
			switch n := v.(type) {
			case float64:
				return n
			case float32:
				return float64(n)
			case int:
				return float64(n)
			case int64:
				return float64(n)
			case string:
				var f float64
				if _, err := fmt.Sscanf(strings.TrimSpace(n), "%f", &f); err == nil {
					return f
				}
			}
		}
	}
	return 0
}

// CalculateBrowserAICost computes estimated USD cost based on platform/model token rates and audio seconds.
func CalculateBrowserAICost(platform, model string, promptTokens, completionTokens int, audioDurationSec float64) float64 {
	combined := strings.ToLower(platform + " " + model)
	var promptRate, completionRate float64
	audioRatePerSec := 0.0001 // ~$0.006 per min (Whisper / Audio standard)

	switch {
	case strings.Contains(combined, "mini") || strings.Contains(combined, "flash") || strings.Contains(combined, "haiku"):
		promptRate = 0.15 / 1_000_000.0
		completionRate = 0.60 / 1_000_000.0
	case strings.Contains(combined, "claude") || strings.Contains(combined, "sonnet") || strings.Contains(combined, "opus"):
		promptRate = 3.00 / 1_000_000.0
		completionRate = 15.00 / 1_000_000.0
	case strings.Contains(combined, "deepseek"):
		promptRate = 0.14 / 1_000_000.0
		completionRate = 0.28 / 1_000_000.0
	case strings.Contains(combined, "gemini"):
		promptRate = 1.25 / 1_000_000.0
		completionRate = 5.00 / 1_000_000.0
	default:
		// Default to standard GPT-4o pricing ($2.50 input / $10.00 output per 1M)
		promptRate = 2.50 / 1_000_000.0
		completionRate = 10.00 / 1_000_000.0
	}

	tokenCost := (float64(promptTokens) * promptRate) + (float64(completionTokens) * completionRate)
	audioCost := audioDurationSec * audioRatePerSec
	return tokenCost + audioCost
}

// UpdateLogReplyBot stores the Reply Bot provider/model/text on an existing intercept log,
// and automatically computes completion tokens, total tokens, and updated cost.
func (m *BrowserAIManager) UpdateLogReplyBot(ctx context.Context, logID, provider, model, text string) error {
	db := m.GetDB()
	if db == nil || strings.TrimSpace(logID) == "" {
		return nil
	}
	var existing BrowserAILog
	_ = db.WithContext(ctx).Where("id = ?", logID).First(&existing).Error

	completionTokens := CountAccurateTokens(text)
	promptTokens := existing.PromptTokens
	if promptTokens == 0 && existing.EstTokens > 0 {
		promptTokens = existing.EstTokens
	}
	totalTokens := promptTokens + completionTokens
	cost := CalculateBrowserAICost(existing.Platform, model, promptTokens, completionTokens, existing.AudioDurationSec)

	defer m.invalidateLogsPage() // the cached first page was taken before this write
	return db.WithContext(ctx).Model(&BrowserAILog{}).Where("id = ?", logID).Updates(map[string]any{
		"reply_bot_provider": SafePromptPreview(provider, 100),
		"reply_bot_model":    SafePromptPreview(model, 100),
		"reply_bot_text":     SanitizeDBString(text),
		"completion_tokens":  completionTokens,
		"total_tokens":       totalTokens,
		"cost":               cost,
	}).Error
}

// UpdateLogTokensAndCost updates input/output/total tokens, audio duration, and cost on an existing intercept log.
func (m *BrowserAIManager) UpdateLogTokensAndCost(ctx context.Context, logID string, promptTokens, completionTokens, totalTokens int, audioDurationSec, cost float64) error {
	db := m.GetDB()
	if db == nil || strings.TrimSpace(logID) == "" {
		return nil
	}
	updates := map[string]any{}
	if promptTokens > 0 {
		updates["prompt_tokens"] = promptTokens
		updates["est_tokens"] = promptTokens
	}
	if completionTokens > 0 {
		updates["completion_tokens"] = completionTokens
	}
	if totalTokens > 0 {
		updates["total_tokens"] = totalTokens
	} else if promptTokens > 0 || completionTokens > 0 {
		updates["total_tokens"] = promptTokens + completionTokens
	}
	if audioDurationSec > 0 {
		updates["audio_duration_sec"] = audioDurationSec
	}
	if cost > 0 {
		updates["cost"] = cost
	}
	if len(updates) == 0 {
		return nil
	}
	defer m.invalidateLogsPage() // the cached first page was taken before this write
	return db.WithContext(ctx).Model(&BrowserAILog{}).Where("id = ?", logID).Updates(updates).Error
}

// MergeLogMetadataJSON merges patch keys into the log row's metadata JSON object.
func (m *BrowserAIManager) MergeLogMetadataJSON(ctx context.Context, logID string, patch map[string]any) error {
	db := m.GetDB()
	if db == nil || strings.TrimSpace(logID) == "" || len(patch) == 0 {
		return nil
	}
	var row BrowserAILog
	if err := db.WithContext(ctx).Select("id", "metadata").Where("id = ?", logID).First(&row).Error; err != nil {
		return err
	}
	meta := map[string]any{}
	if strings.TrimSpace(row.Metadata) != "" {
		_ = json.Unmarshal([]byte(row.Metadata), &meta)
		if meta == nil {
			meta = map[string]any{}
		}
	}
	for k, v := range patch {
		meta[k] = v
	}
	b, err := json.Marshal(meta)
	if err != nil {
		return err
	}
	return db.WithContext(ctx).Model(&BrowserAILog{}).Where("id = ?", logID).Update("metadata", SanitizeDBString(string(b))).Error
}

// UpdateLogActionStatus updates action/status after Reply Bot "all questions" mode answers.
func (m *BrowserAIManager) UpdateLogActionStatus(ctx context.Context, logID, action, status string) error {
	db := m.GetDB()
	if db == nil || strings.TrimSpace(logID) == "" {
		return nil
	}
	updates := map[string]any{}
	if strings.TrimSpace(action) != "" {
		updates["action"] = action
	}
	if strings.TrimSpace(status) != "" {
		updates["status"] = status
	}
	if len(updates) == 0 {
		return nil
	}
	defer m.invalidateLogsPage() // the cached first page was taken before this write
	return db.WithContext(ctx).Model(&BrowserAILog{}).Where("id = ?", logID).Updates(updates).Error
}

// NormalizeGuardRuleAction canonicalizes rule actions. Supported: BLOCK, REDACT, WARN.
// Legacy ALERT maps to WARN.
func NormalizeGuardRuleAction(action string) string {
	a := strings.ToUpper(strings.TrimSpace(action))
	switch a {
	case "REDACT", "REDACTED", "MASK", "MASKED":
		return "REDACT"
	case "WARN", "WARNED", "WARNING", "ALERT":
		return "WARN"
	case "ALLOW", "ALLOWED", "PASSTHROUGH", "PASS", "LOG", "LOG_ONLY":
		return "ALLOW"
	default:
		return "BLOCK"
	}
}

// GuardRulesInScope drops ALLOW rules and rules scoped away from this agent (unknown
// agent keeps every scope), then orders BLOCK > REDACT > WARN.
func (m *BrowserAIManager) GuardRulesInScope(ctx context.Context, rules []BrowserGuardRule, agentID string) []BrowserGuardRule {
	agentID = strings.TrimSpace(agentID)
	var email, user, upn string
	var org *AgentOrgContext
	if agentID != "" {
		email, user, upn = m.ResolveAgentScopeIdentity(ctx, agentID, "", "", "")
		org = m.ResolveAgentOrgContext(ctx, email, user, upn)
	}
	known := email != "" || user != "" || upn != ""
	out := make([]BrowserGuardRule, 0, len(rules))
	for _, r := range rules {
		if NormalizeGuardRuleAction(r.Action) == "ALLOW" {
			continue
		}
		if known && !ScopeAppliesToAgent(r.ScopeType, r.ScopeID, r.ScopeLabel, email, user, upn, org) {
			continue
		}
		out = append(out, r)
	}
	SortGuardRulesByPriority(out)
	return out
}

// GuardRuleActionRank orders decisions: BLOCK > REDACT > WARN > ALLOW.
func GuardRuleActionRank(action string) int {
	switch NormalizeGuardRuleAction(action) {
	case "BLOCK":
		return 3
	case "REDACT":
		return 2
	case "WARN":
		return 1
	default:
		return 0
	}
}

// SortGuardRulesByPriority puts BLOCK rules first, then REDACT, then WARN (stable).
func SortGuardRulesByPriority(rules []BrowserGuardRule) {
	sort.SliceStable(rules, func(i, j int) bool {
		return GuardRuleActionRank(rules[i].Action) > GuardRuleActionRank(rules[j].Action)
	})
}

// NormalizeGuardRuleSeverity canonicalizes rule severity. Supported: CRITICAL, HIGH, MEDIUM.
// Legacy LOW maps to MEDIUM.
func NormalizeGuardRuleSeverity(severity string) string {
	s := strings.ToUpper(strings.TrimSpace(severity))
	switch s {
	case "CRITICAL":
		return "CRITICAL"
	case "MEDIUM", "LOW":
		return "MEDIUM"
	case "HIGH":
		return "HIGH"
	case "":
		return "HIGH"
	default:
		return "HIGH"
	}
}

// FormatWarnedForwardPrompt is what ChatGPT/browser receives on REDACT: full original prompt + notice.
// Prompt Logs still store the original prompt only.
func FormatWarnedForwardPrompt(original, warningMessage string) string {
	w := strings.TrimSpace(warningMessage)
	if w == "" {
		w = "This prompt triggered a Gateway Guard redaction policy."
	}
	return strings.TrimRight(original, " \t\r\n") + "\n\n[GATEWAY REDACTED] " + w
}

// FormatWarningForwardPrompt is what ChatGPT/browser receives on WARN: full original prompt + warning.
func FormatWarningForwardPrompt(original, warningMessage string) string {
	w := strings.TrimSpace(warningMessage)
	if w == "" {
		w = "This prompt triggered a Gateway Guard warning policy."
	}
	return strings.TrimRight(original, " \t\r\n") + "\n\n[GATEWAY WARNING] " + w
}

// SecurityReplyForRule returns the admin warning, or a clear Guard fallback so clients
// always have something to show on Block (never an empty / faux AI "blocked msg").
func SecurityReplyForRule(ruleTriggered, warningMessage string) string {
	w := strings.TrimSpace(warningMessage)
	if w != "" {
		return w
	}
	rule := strings.TrimSpace(ruleTriggered)
	if rule != "" {
		return "Blocked by YP-Raksha Security Policy (" + rule + "). Your message was not sent."
	}
	return "Blocked by YP-Raksha Security Policy. Your message was not sent."
}

func hashUninstallKey(plaintext string) string {
	sum := sha256.Sum256([]byte(strings.TrimSpace(plaintext)))
	return hex.EncodeToString(sum[:])
}

func generateAgentUninstallKeyPlain() (string, error) {
	buf := make([]byte, 24)
	if _, err := rand.Read(buf); err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(buf), nil
}

func sealAgentUninstallKey(plain string) string {
	plain = strings.TrimSpace(plain)
	if plain == "" {
		return ""
	}
	if encrypt.IsEnabled() {
		if enc, err := encrypt.Encrypt(plain); err == nil && enc != "" && enc != plain {
			return "enc:" + enc
		}
	}
	return "b64:" + base64.StdEncoding.EncodeToString([]byte(plain))
}

// promoteUninstallKeySeal rewrites a reversible b64 copy to AES-GCM once server encryption is on.
func promoteUninstallKeySeal(sealed, plain string) string {
	if !strings.HasPrefix(strings.TrimSpace(sealed), "b64:") || !encrypt.IsEnabled() {
		return ""
	}
	next := sealAgentUninstallKey(plain)
	if strings.HasPrefix(next, "enc:") {
		return next
	}
	return ""
}

func validateCompanyUninstallKey(plain string) error {
	plain = strings.TrimSpace(plain)
	if len(plain) < 12 {
		return fmt.Errorf("company uninstall key must be at least 12 characters")
	}
	if plain == "12345678" {
		return fmt.Errorf("that uninstall key is not allowed")
	}
	return nil
}

func openAgentUninstallKey(sealed string) (string, error) {
	sealed = strings.TrimSpace(sealed)
	if sealed == "" {
		return "", fmt.Errorf("no uninstall key stored")
	}
	switch {
	case strings.HasPrefix(sealed, "enc:"):
		return encrypt.Decrypt(strings.TrimPrefix(sealed, "enc:"))
	case strings.HasPrefix(sealed, "b64:"):
		raw, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(sealed, "b64:"))
		if err != nil {
			return "", err
		}
		return string(raw), nil
	default:
		return "", fmt.Errorf("unknown uninstall key encoding")
	}
}

func assignAgentUninstallKey(agent *BrowserAIAgent) (plaintext string, err error) {
	if agent == nil {
		return "", fmt.Errorf("nil agent")
	}
	plain, err := generateAgentUninstallKeyPlain()
	if err != nil {
		return "", err
	}
	now := time.Now().UTC()
	agent.UninstallKeyHash = hashUninstallKey(plain)
	agent.UninstallKeyEnc = sealAgentUninstallKey(plain)
	agent.UninstallKeyRotatedAt = &now
	agent.HasUninstallKey = true
	return plain, nil
}

// IsAgentUninstallKeyExpired reports whether an agent's daily rolling uninstall key has expired.
// Keys are valid for a rolling 24 hours from rotated_at (matches UI "auto-rotates every 24h").
func IsAgentUninstallKeyExpired(rotatedAt *time.Time) bool {
	if rotatedAt == nil || rotatedAt.IsZero() {
		return true
	}
	return time.Now().UTC().Sub(rotatedAt.UTC()) >= 24*time.Hour
}

func markAgentUninstallKeyFlag(agent *BrowserAIAgent) {
	if agent == nil {
		return
	}
	agent.HasUninstallKey = strings.TrimSpace(agent.UninstallKeyHash) != ""
}

func (m *BrowserAIManager) ensureAgentSettings(ctx context.Context) (*BrowserAIAgentSettings, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	var settings BrowserAIAgentSettings
	if err := db.WithContext(ctx).Where("id = ?", BrowserAIAgentSettingsID).First(&settings).Error; err != nil {
		settings = BrowserAIAgentSettings{
			ID:                  BrowserAIAgentSettingsID,
			RequireUninstallKey: true,
			UpdatedAt:           time.Now(),
		}
		if createErr := db.WithContext(ctx).Create(&settings).Error; createErr != nil {
			return nil, createErr
		}
	}
	settings.RequireUninstallKey = true
	settings.KeyConfigured = strings.TrimSpace(settings.UninstallKeyHash) != ""
	return &settings, nil
}

func (m *BrowserAIManager) GetAgentSettings(ctx context.Context) (*BrowserAIAgentSettings, error) {
	return m.ensureAgentSettings(ctx)
}

func (m *BrowserAIManager) SaveUninstallKey(ctx context.Context, plaintext, updatedBy string, requireKey *bool) (*BrowserAIAgentSettings, error) {
	db := m.GetDB()
	if _, err := m.ensureAgentSettings(ctx); err != nil {
		return nil, err
	}
	updates := map[string]any{
		"updated_at": time.Now(),
		"updated_by": strings.TrimSpace(updatedBy),
		// Company policy: uninstall is always key-gated (Settings / CLI / remote).
		"require_uninstall_key": true,
	}
	if plaintext = strings.TrimSpace(plaintext); plaintext != "" {
		if err := validateCompanyUninstallKey(plaintext); err != nil {
			return nil, err
		}
		updates["uninstall_key_hash"] = hashUninstallKey(plaintext)
		updates["uninstall_key_enc"] = sealAgentUninstallKey(plaintext)
	}
	_ = requireKey // ignored — key is always required
	if err := db.WithContext(ctx).Model(&BrowserAIAgentSettings{}).Where("id = ?", BrowserAIAgentSettingsID).Updates(updates).Error; err != nil {
		return nil, err
	}
	return m.ensureAgentSettings(ctx)
}

// GetCompanyUninstallKeyReveal returns the plaintext company uninstall key if configured.
func (m *BrowserAIManager) GetCompanyUninstallKeyReveal(ctx context.Context) (string, error) {
	db := m.GetDB()
	if db == nil {
		return "", fmt.Errorf("database not initialized")
	}
	settings, err := m.ensureAgentSettings(ctx)
	if err != nil {
		return "", err
	}
	if strings.TrimSpace(settings.UninstallKeyEnc) != "" {
		plain, err := openAgentUninstallKey(settings.UninstallKeyEnc)
		if err == nil && plain != "" {
			if upgraded := promoteUninstallKeySeal(settings.UninstallKeyEnc, plain); upgraded != "" {
				_ = db.WithContext(ctx).Model(&BrowserAIAgentSettings{}).Where("id = ?", BrowserAIAgentSettingsID).Update("uninstall_key_enc", upgraded)
			}
			return plain, nil
		}
	}
	return "", fmt.Errorf("no company uninstall key stored")
}

func (m *BrowserAIManager) VerifyUninstallKey(ctx context.Context, plaintext string) (bool, *BrowserAIAgentSettings, error) {
	db := m.GetDB()
	if db == nil {
		return false, nil, fmt.Errorf("database not initialized")
	}
	var settings BrowserAIAgentSettings
	if err := db.WithContext(ctx).Where("id = ?", BrowserAIAgentSettingsID).First(&settings).Error; err != nil {
		return false, nil, err
	}
	settings.RequireUninstallKey = true
	settings.KeyConfigured = strings.TrimSpace(settings.UninstallKeyHash) != ""
	// No key configured → unlock nothing. Admin must set a company key first.
	if !settings.KeyConfigured {
		return false, &settings, nil
	}
	ok := hashUninstallKey(plaintext) == settings.UninstallKeyHash
	return ok, &settings, nil
}

// VerifyAgentUninstallKey accepts the per-Guard key OR the company uninstall key.
func (m *BrowserAIManager) VerifyAgentUninstallKey(ctx context.Context, agentID, plaintext string) (bool, *BrowserAIAgentSettings, error) {
	db := m.GetDB()
	plaintext = strings.TrimSpace(plaintext)
	agentID = strings.TrimSpace(agentID)
	if plaintext == "" {
		return false, nil, nil
	}

	// Prefer per-Guard key when agent_id is known.
	if agentID != "" && db != nil {
		var agent BrowserAIAgent
		err := db.WithContext(ctx).Where("id = ?", agentID).First(&agent).Error
		if err == nil && strings.TrimSpace(agent.UninstallKeyHash) != "" {
			// Same expiry rule as reveal/auto-rotate, so yesterday's key stops working
			// the moment the admin UI shows today's key.
			if !IsAgentUninstallKeyExpired(agent.UninstallKeyRotatedAt) && hashUninstallKey(plaintext) == agent.UninstallKeyHash {
				settings, sErr := m.GetAgentSettings(ctx)
				return true, settings, sErr
			}
		}
	}

	// Fallback: company-wide uninstall key still works for any Guard.
	return m.VerifyUninstallKey(ctx, plaintext)
}

// GetAgentUninstallKeyReveal returns the plaintext Guard uninstall key for admin UI.
// Missing or expired daily keys are automatically regenerated.
func (m *BrowserAIManager) GetAgentUninstallKeyReveal(ctx context.Context, agentID string) (plaintext string, agent *BrowserAIAgent, err error) {
	db := m.GetDB()
	if db == nil {
		return "", nil, fmt.Errorf("database not initialized")
	}
	agentID = strings.TrimSpace(agentID)
	if agentID == "" {
		return "", nil, fmt.Errorf("agent id is required")
	}
	var row BrowserAIAgent
	if err := db.WithContext(ctx).Where("id = ?", agentID).First(&row).Error; err != nil {
		return "", nil, err
	}
	if strings.TrimSpace(row.UninstallKeyEnc) != "" && !IsAgentUninstallKeyExpired(row.UninstallKeyRotatedAt) {
		plain, openErr := openAgentUninstallKey(row.UninstallKeyEnc)
		if openErr == nil && plain != "" {
			if upgraded := promoteUninstallKeySeal(row.UninstallKeyEnc, plain); upgraded != "" {
				row.UninstallKeyEnc = upgraded
				_ = db.WithContext(ctx).Model(&BrowserAIAgent{}).Where("id = ?", row.ID).Update("uninstall_key_enc", upgraded)
			}
			markAgentUninstallKeyFlag(&row)
			return plain, &row, nil
		}
		// Decrypt failed but hash is still valid for verify — do not silently rotate.
		if strings.TrimSpace(row.UninstallKeyHash) != "" {
			return "", nil, fmt.Errorf("cannot reveal uninstall key; use force rotate")
		}
	}
	// Expired or missing -> auto-rotate daily key for today!
	plain, genErr := assignAgentUninstallKey(&row)
	if genErr != nil {
		return "", nil, genErr
	}
	row.UpdatedAt = time.Now()
	if err := db.WithContext(ctx).Model(&BrowserAIAgent{}).Where("id = ?", row.ID).Updates(map[string]any{
		"uninstall_key_hash":       row.UninstallKeyHash,
		"uninstall_key_enc":        row.UninstallKeyEnc,
		"uninstall_key_rotated_at": row.UninstallKeyRotatedAt,
		"updated_at":               row.UpdatedAt,
	}).Error; err != nil {
		return "", nil, err
	}
	markAgentUninstallKeyFlag(&row)
	return plain, &row, nil
}

// RotateAgentUninstallKey issues a new per-Guard uninstall key.
func (m *BrowserAIManager) RotateAgentUninstallKey(ctx context.Context, agentID string) (plaintext string, agent *BrowserAIAgent, err error) {
	db := m.GetDB()
	if db == nil {
		return "", nil, fmt.Errorf("database not initialized")
	}
	agentID = strings.TrimSpace(agentID)
	if agentID == "" {
		return "", nil, fmt.Errorf("agent id is required")
	}
	var row BrowserAIAgent
	if err := db.WithContext(ctx).Where("id = ?", agentID).First(&row).Error; err != nil {
		return "", nil, err
	}
	plain, genErr := assignAgentUninstallKey(&row)
	if genErr != nil {
		return "", nil, genErr
	}
	row.UpdatedAt = time.Now()
	if err := db.WithContext(ctx).Model(&BrowserAIAgent{}).Where("id = ?", row.ID).Updates(map[string]any{
		"uninstall_key_hash":       row.UninstallKeyHash,
		"uninstall_key_enc":        row.UninstallKeyEnc,
		"uninstall_key_rotated_at": row.UninstallKeyRotatedAt,
		"updated_at":               row.UpdatedAt,
	}).Error; err != nil {
		return "", nil, err
	}
	markAgentUninstallKeyFlag(&row)
	return plain, &row, nil
}

func (m *BrowserAIManager) UpsertAgentHeartbeat(ctx context.Context, incoming *BrowserAIAgent) (*BrowserAIAgent, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	if incoming == nil || strings.TrimSpace(incoming.ID) == "" {
		return nil, fmt.Errorf("agent id is required")
	}
	if lockErr := m.BlockAgentIfLicenseRevoked(ctx); lockErr != nil {
		return nil, lockErr
	}
	now := time.Now()
	var existing BrowserAIAgent
	err := db.WithContext(ctx).Where("id = ?", incoming.ID).First(&existing).Error
	if err != nil && !errors.Is(err, gorm.ErrRecordNotFound) {
		return nil, err // a known laptop must not be registered again because of a slow database
	}
	if err != nil {
		// Enforce enterprise seat quota on new laptop registrations
		if quotaErr := m.CheckSeatQuotaEnforcement(ctx, incoming.ID, incoming.Hostname, incoming.MacAddress); quotaErr != nil {
			return nil, quotaErr
		}

		agent := BrowserAIAgent{
			ID:              strings.TrimSpace(incoming.ID),
			Hostname:        strings.TrimSpace(incoming.Hostname),
			Username:        strings.TrimSpace(incoming.Username),
			ContactEmail:    preferEmail(incoming.ContactEmail, incoming.Username),
			IPAddress:       strings.TrimSpace(incoming.IPAddress),
			MacAddress:      strings.TrimSpace(incoming.MacAddress),
			TransportName:   nicGUIDFromTransport(incoming.TransportName),
			OSVersion:       strings.TrimSpace(incoming.OSVersion),
			AgentVersion:    strings.TrimSpace(incoming.AgentVersion),
			AgentType:       NormalizeBrowserAIAgentType(incoming.AgentType),
			HealthStatus:    strings.TrimSpace(incoming.HealthStatus),
			HealthDetail:    strings.TrimSpace(incoming.HealthDetail),
			Status:          AgentStatusActive,
			ExtensionStatus: firstNonEmpty(strings.TrimSpace(incoming.ExtensionStatus), "installed"),
			ADDomain:        strings.TrimSpace(incoming.ADDomain),
			ADUpn:           strings.TrimSpace(incoming.ADUpn),
			ADGroups:        strings.TrimSpace(incoming.ADGroups),
			DomainUser:      firstNonEmpty(strings.TrimSpace(incoming.DomainUser), strings.TrimSpace(incoming.Username)),
			IsDomainJoined:  incoming.IsDomainJoined,
			LastSeenAt:      now,
			InstalledAt:     now,
			CreatedAt:       now,
			UpdatedAt:       now,
		}
		if incoming.ExtensionStatus != "" {
			agent.ExtensionStatus = incoming.ExtensionStatus
		} else {
			agent.ExtensionStatus = "installed"
		}
		agent.ExtensionStatusStartedAt = &now
		if incoming.ExtensionStatus == "connected" {
			agent.ExtensionLastSeenAt = &now
		}
		if incoming.ExtensionInstances != nil {
			agent.ExtensionInstances = incoming.ExtensionInstances
		}
		if incoming.SeenAIEmails != nil {
			agent.SeenAIEmails = mergeAgentSeenAIEmails(nil, incoming.SeenAIEmails)
		}
		if agent.ContactEmail == "" && agent.ADUpn != "" {
			agent.ContactEmail = agent.ADUpn
		}
		if agent.AgentVersion != "" {
			agent.VersionUpdatedAt = &now
		}
		if sha := strings.TrimSpace(incoming.ProxyBundleSHA); sha != "" {
			agent.ProxyBundleSHA = sha
			agent.ProxyBundleUpdatedAt = &now
		}
		// Reinstall on the same laptop gets a new Guard ID — keep the admin-saved contact email.
		if agent.Hostname != "" {
			var prev BrowserAIAgent
			if db.WithContext(ctx).
				Where("LOWER(hostname) = ? AND contact_email_pinned = ?", strings.ToLower(agent.Hostname), true).
				Order("updated_at DESC").First(&prev).Error == nil {
				agent.ContactEmail = prev.ContactEmail
				agent.ContactEmailPinned = true
			}
		}
		if _, genErr := assignAgentUninstallKey(&agent); genErr != nil {
			return nil, fmt.Errorf("generate guard uninstall key: %w", genErr)
		}
		if createErr := db.WithContext(ctx).Create(&agent).Error; createErr != nil {
			return nil, createErr
		}
		if err := recordAgentExtensionStatus(ctx, db, agent.ID, agent.ExtensionStatus, now); err != nil {
			return nil, err
		}
		m.purgeHostDuplicates(ctx, agent.ID, agent.Hostname, agent.MacAddress)
		markAgentUninstallKeyFlag(&agent)
		return &agent, nil
	}

	existing.Hostname = firstNonEmpty(strings.TrimSpace(incoming.Hostname), existing.Hostname)

	existing.Username = firstNonEmpty(strings.TrimSpace(incoming.Username), existing.Username)
	if !existing.ContactEmailPinned {
		if ce := preferEmail(incoming.ContactEmail, ""); ce != "" {
			existing.ContactEmail = ce
		} else if strings.TrimSpace(existing.ContactEmail) == "" {
			existing.ContactEmail = preferEmail("", existing.Username)
		}
		if existing.ContactEmail == "" && strings.TrimSpace(incoming.ADUpn) != "" {
			existing.ContactEmail = strings.TrimSpace(incoming.ADUpn)
		}
	}
	existing.IPAddress = firstNonEmpty(strings.TrimSpace(incoming.IPAddress), existing.IPAddress)
	existing.MacAddress = firstNonEmpty(strings.TrimSpace(incoming.MacAddress), existing.MacAddress)
	if t := nicGUIDFromTransport(incoming.TransportName); t != "" {
		existing.TransportName = t
	}
	existing.OSVersion = firstNonEmpty(strings.TrimSpace(incoming.OSVersion), existing.OSVersion)
	if v := strings.TrimSpace(incoming.ADDomain); v != "" {
		existing.ADDomain = v
	}
	if v := strings.TrimSpace(incoming.ADUpn); v != "" {
		existing.ADUpn = v
	}
	if v := strings.TrimSpace(incoming.ADGroups); v != "" {
		existing.ADGroups = v
	}
	if v := strings.TrimSpace(incoming.DomainUser); v != "" {
		existing.DomainUser = v
	}
	existing.IsDomainJoined = incoming.IsDomainJoined
	if v := strings.TrimSpace(incoming.AgentVersion); v != "" && (v != existing.AgentVersion || existing.VersionUpdatedAt == nil) {
		existing.AgentVersion = v
		existing.VersionUpdatedAt = &now
	}
	if sha := strings.TrimSpace(incoming.ProxyBundleSHA); sha != existing.ProxyBundleSHA {
		existing.ProxyBundleSHA = sha
		existing.ProxyBundleUpdatedAt = &now
	}
	if at := strings.TrimSpace(incoming.AgentType); at != "" {
		existing.AgentType = NormalizeBrowserAIAgentType(at)
	} else if strings.TrimSpace(existing.AgentType) == "" {
		existing.AgentType = "endpoint"
	}
	if strings.EqualFold(existing.HealthStatus, "tampered") {
		// Retain tampered security flag until administrator clears it or authorized uninstall completes
		if strings.EqualFold(incoming.HealthStatus, "tampered") && strings.TrimSpace(incoming.HealthDetail) != "" {
			existing.HealthDetail = strings.TrimSpace(incoming.HealthDetail)
		}
	} else if strings.EqualFold(strings.TrimSpace(incoming.HealthStatus), "tampered") &&
		strings.Contains(strings.ToLower(existing.HealthDetail), "resolved by administrator") {
		// Admin already Acknowledged — do not let a leftover local tamper.flag on the
		// laptop re-poison health via heartbeat. Fresh invalid-key / kill reports still
		// go through RecordAgentTamper and overwrite this detail.
	} else if hs := strings.TrimSpace(incoming.HealthStatus); hs != "" {
		existing.HealthStatus = hs
		if hd := strings.TrimSpace(incoming.HealthDetail); hd != "" {
			existing.HealthDetail = hd
		}
	}
	if es := strings.TrimSpace(incoming.ExtensionStatus); es != "" {
		if !strings.EqualFold(existing.ExtensionStatus, es) || existing.ExtensionStatusStartedAt == nil {
			existing.ExtensionStatusStartedAt = &now
		}
		existing.ExtensionStatus = es
		if es == "connected" {
			existing.ExtensionLastSeenAt = &now
		}
	} else if existing.ExtensionStatus == "" {
		if existing.ExtensionStatus != "installed" || existing.ExtensionStatusStartedAt == nil {
			existing.ExtensionStatusStartedAt = &now
		}
		existing.ExtensionStatus = "installed"
	}
	if incoming.ExtensionInstances != nil {
		// Older Guards send no list — keep the last one instead of wiping it.
		existing.ExtensionInstances = incoming.ExtensionInstances
	}
	if incoming.SeenAIEmails != nil {
		existing.SeenAIEmails = mergeAgentSeenAIEmails(existing.SeenAIEmails, incoming.SeenAIEmails)
	}
	existing.LastSeenAt = now
	existing.UpdatedAt = now
	if existing.Status == AgentStatusUninstalled {
		// Trailing heartbeats during uninstall stay uninstalled. A later install of the
		// same Guard ID (agent_id.txt survived) becomes active again after the grace window.
		if existing.UninstalledAt == nil || now.Sub(*existing.UninstalledAt) > 15*time.Second {
			if quotaErr := m.CheckSeatQuotaEnforcement(ctx, existing.ID, existing.Hostname, existing.MacAddress); quotaErr != nil {
				return nil, quotaErr
			}
			existing.Status = AgentStatusActive
			existing.UninstallRequested = false
			existing.UninstalledAt = nil
		}
	} else if existing.Status == AgentStatusPaused {
		// Agent is in temporary standby / paused mode.
		existing.Status = AgentStatusPaused
	} else if existing.UninstallRequested || existing.Status == AgentStatusUninstallPending {
		existing.Status = AgentStatusUninstallPending
		existing.UninstallRequested = true
	} else {
		existing.Status = AgentStatusActive
		existing.UninstalledAt = nil
	}
	if existing.Status == AgentStatusUninstalled {
		existing.ExtensionStatus = "uninstalled"
	}
	// Backfill per-Guard uninstall key or auto-rotate if daily key expired.
	if strings.TrimSpace(existing.UninstallKeyHash) == "" || IsAgentUninstallKeyExpired(existing.UninstallKeyRotatedAt) {
		if _, genErr := assignAgentUninstallKey(&existing); genErr != nil {
			return nil, fmt.Errorf("generate guard uninstall key: %w", genErr)
		}
	}
	if err := db.WithContext(ctx).Save(&existing).Error; err != nil {
		return nil, err
	}
	if err := recordAgentExtensionStatus(ctx, db, existing.ID, existing.ExtensionStatus, now); err != nil {
		return nil, err
	}
	if existing.Status == AgentStatusActive {
		m.purgeHostDuplicates(ctx, existing.ID, existing.Hostname, existing.MacAddress)
	}
	markAgentUninstallKeyFlag(&existing)
	return &existing, nil
}

// purgeHostDuplicates removes re-registered rows for the same physical machine.
// Match is hostname + exact hardware MAC only. Never collapse agents on
// hostname+username alone (default Mac names like Apples-MacBook-Air + user
// "apple" are shared across distinct laptops). Empty/placeholder MACs are
// skipped so a machine that failed to report MAC cannot delete another.
func (m *BrowserAIManager) purgeHostDuplicates(ctx context.Context, keepID, hostname, macAddress string) {
	db := m.GetDB()
	if db == nil || strings.TrimSpace(hostname) == "" {
		return
	}
	hostLower := strings.ToLower(strings.TrimSpace(hostname))
	macClean := strings.ToLower(strings.TrimSpace(macAddress))
	// Also reject macOS privacy placeholders (02:00:00:00:00:00 / 02-00-…).
	macNorm := strings.ReplaceAll(macClean, "-", ":")
	if macClean == "" || macClean == "—" || macNorm == "00:00:00:00:00:00" || macNorm == "02:00:00:00:00:00" ||
		strings.HasPrefix(macNorm, "00:00") || strings.HasPrefix(macNorm, "02:00:00") {
		return
	}

	var dupIDs []string
	if err := db.WithContext(ctx).Model(&BrowserAIAgent{}).
		Where("id != ? AND LOWER(hostname) = ? AND LOWER(mac_address) = ?", keepID, hostLower, macClean).
		Pluck("id", &dupIDs).Error; err == nil && len(dupIDs) > 0 {
		_ = db.WithContext(ctx).Model(&BrowserAILog{}).Where("agent_id IN ?", dupIDs).Update("agent_id", keepID).Error
		_ = db.WithContext(ctx).Where("id IN ?", dupIDs).Delete(&BrowserAIAgent{}).Error
	}
}

// AutoRotateDailyAgentUninstallKeys scans active agents and auto-rotates any expired daily uninstall keys.
func (m *BrowserAIManager) AutoRotateDailyAgentUninstallKeys(ctx context.Context) (int, error) {
	db := m.GetDB()
	if db == nil {
		return 0, nil
	}

	var agents []BrowserAIAgent
	if err := db.WithContext(ctx).Where("status != ?", AgentStatusUninstalled).Find(&agents).Error; err != nil {
		return 0, err
	}

	rotatedCount := 0
	var firstErr error
	for i := range agents {
		if IsAgentUninstallKeyExpired(agents[i].UninstallKeyRotatedAt) || strings.TrimSpace(agents[i].UninstallKeyHash) == "" {
			if _, err := assignAgentUninstallKey(&agents[i]); err != nil {
				if firstErr == nil {
					firstErr = err
				}
				continue
			}
			agents[i].UpdatedAt = time.Now()
			if err := db.WithContext(ctx).Model(&BrowserAIAgent{}).Where("id = ?", agents[i].ID).Updates(map[string]any{
				"uninstall_key_hash":       agents[i].UninstallKeyHash,
				"uninstall_key_enc":        agents[i].UninstallKeyEnc,
				"uninstall_key_rotated_at": agents[i].UninstallKeyRotatedAt,
				"updated_at":               agents[i].UpdatedAt,
			}).Error; err != nil {
				if firstErr == nil {
					firstErr = err
				}
				continue
			}
			rotatedCount++
		}
	}
	return rotatedCount, firstErr
}

func nicGUIDFromTransport(raw string) string {
	s := strings.TrimSpace(raw)
	if s == "" {
		return ""
	}
	if m := nicGUID.FindString(s); m != "" {
		return strings.ToUpper(m)
	}
	// macOS / Linux: keep "Wi-Fi", "Ethernet", "en0" — not Windows GUID-only.
	if len(s) > 80 {
		s = s[:80]
	}
	return s
}

func firstNonEmpty(values ...string) string {
	for _, v := range values {
		if strings.TrimSpace(v) != "" {
			return v
		}
	}
	return ""
}

// recordAgentExtensionStatus stores only state transitions, not every heartbeat.
// Timestamps are when the gateway observed the state reported by Guard.
func recordAgentExtensionStatus(ctx context.Context, db *gorm.DB, agentID, status string, observedAt time.Time) error {
	if db == nil {
		return fmt.Errorf("browser AI database is not connected")
	}
	agentID = strings.TrimSpace(agentID)
	status = strings.ToLower(strings.TrimSpace(status))
	if agentID == "" || status == "" {
		return nil
	}
	return db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var latest BrowserAIAgentExtensionStatusEvent
		err := tx.Where("agent_id = ?", agentID).
			Order("started_at DESC").Order("created_at DESC").First(&latest).Error
		if err != nil && err != gorm.ErrRecordNotFound {
			return err
		}
		if err == nil {
			if strings.EqualFold(latest.Status, status) {
				return nil
			}
			if latest.EndedAt == nil {
				if err := tx.Model(&BrowserAIAgentExtensionStatusEvent{}).
					Where("id = ? AND ended_at IS NULL", latest.ID).
					Update("ended_at", observedAt).Error; err != nil {
					return err
				}
			}
		}
		return tx.Create(&BrowserAIAgentExtensionStatusEvent{
			ID:        uuid.New().String(),
			AgentID:   agentID,
			Status:    status,
			StartedAt: observedAt,
			CreatedAt: observedAt,
		}).Error
	})
}

// ApplyExtensionHistoryAutoDelete purges extension lifecycle events older than 7 days (default retention).
func (m *BrowserAIManager) ApplyExtensionHistoryAutoDelete(ctx context.Context) *time.Time {
	db := m.GetDB()
	if db == nil {
		return nil
	}
	cutoff := time.Now().Add(-7 * 24 * time.Hour)
	_ = db.WithContext(ctx).Where("created_at < ?", cutoff).Delete(&BrowserAIAgentExtensionStatusEvent{}).Error
	return &cutoff
}

// ClearAgentExtensionStatusHistory purges all recorded extension events for a specific agent.
func (m *BrowserAIManager) ClearAgentExtensionStatusHistory(ctx context.Context, agentID string) error {
	db := m.GetDB()
	if db == nil {
		return fmt.Errorf("browser AI database is not connected")
	}
	agentID = strings.TrimSpace(agentID)
	if agentID == "" {
		return fmt.Errorf("agent id is required")
	}
	return db.WithContext(ctx).Where("agent_id = ?", agentID).Delete(&BrowserAIAgentExtensionStatusEvent{}).Error
}

// ListAgentExtensionStatusHistory returns the newest observed state intervals first.
func (m *BrowserAIManager) ListAgentExtensionStatusHistory(ctx context.Context, agentID string, limit int) ([]BrowserAIAgentExtensionStatusEvent, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("browser AI database is not connected")
	}
	// Automatically purge events older than 7 days
	m.ApplyExtensionHistoryAutoDelete(ctx)

	agentID = strings.TrimSpace(agentID)
	if agentID == "" {
		return nil, fmt.Errorf("agent id is required")
	}
	if limit <= 0 || limit > 500 {
		limit = 200
	}
	events := make([]BrowserAIAgentExtensionStatusEvent, 0)
	err := db.WithContext(ctx).Where("agent_id = ?", agentID).
		Order("started_at DESC").Order("created_at DESC").Limit(limit).Find(&events).Error
	if err == nil && len(events) == 0 {
		// Populate initial event from current state so history is immediately visible
		var ag BrowserAIAgent
		if db.WithContext(ctx).Where("id = ?", agentID).First(&ag).Error == nil {
			start := ag.LastSeenAt
			if ag.ExtensionStatusStartedAt != nil && !ag.ExtensionStatusStartedAt.IsZero() {
				start = *ag.ExtensionStatusStartedAt
			} else if ag.ExtensionLastSeenAt != nil && !ag.ExtensionLastSeenAt.IsZero() {
				start = *ag.ExtensionLastSeenAt
			}
			st := ag.ExtensionStatus
			if ag.Status == AgentStatusUninstalled || ag.UninstallRequested {
				st = "uninstalled"
			} else if st == "" {
				st = "installed"
			}
			initEvent := BrowserAIAgentExtensionStatusEvent{
				ID:        uuid.New().String(),
				AgentID:   agentID,
				Status:    st,
				StartedAt: start,
				CreatedAt: time.Now(),
			}
			_ = db.WithContext(ctx).Create(&initEvent).Error
			events = append(events, initEvent)
		}
	}
	return events, err
}

func loadLocalHostIdentity() {
	localHostIdentityOnce.Do(func() {
		localHostIPsCached = map[string]struct{}{}
		if h, err := os.Hostname(); err == nil {
			localHostNameCached = strings.ToLower(strings.TrimSpace(h))
		}
		ifaces, err := net.Interfaces()
		if err != nil {
			return
		}
		for _, iface := range ifaces {
			addrs, err := iface.Addrs()
			if err != nil {
				continue
			}
			for _, addr := range addrs {
				var ip net.IP
				switch v := addr.(type) {
				case *net.IPNet:
					ip = v.IP
				case *net.IPAddr:
					ip = v.IP
				}
				if ip == nil || ip.IsLoopback() {
					continue
				}
				if v4 := ip.To4(); v4 != nil {
					localHostIPsCached[v4.String()] = struct{}{}
				}
			}
		}
	})
}

func agentBelongsToThisHost(agent *BrowserAIAgent) bool {
	if agent == nil {
		return false
	}
	loadLocalHostIdentity()
	host := strings.ToLower(strings.TrimSpace(agent.Hostname))
	if host != "" && localHostNameCached != "" && host == localHostNameCached {
		return true
	}
	ip := strings.TrimSpace(agent.IPAddress)
	if ip != "" {
		if _, ok := localHostIPsCached[ip]; ok {
			return true
		}
	}
	return false
}

func probeLocalGuardListening() bool {
	addrs := localGuardProbeAddrsFromEnv()
	if len(addrs) == 0 {
		return false
	}
	for _, addr := range addrs {
		conn, err := net.DialTimeout("tcp", addr, 600*time.Millisecond)
		if err == nil {
			_ = conn.Close()
			return true
		}
	}
	return false
}

func probeHostReachable(ip string) bool {
	ip = strings.TrimSpace(ip)
	parsed := net.ParseIP(ip)
	if ip == "" || parsed == nil || parsed.IsLoopback() || parsed.IsUnspecified() {
		return false
	}
	ports := hostReachabilityPortsFromEnv()
	if len(ports) == 0 {
		// No ports configured — do not guess; treat host as unreachable for remote uninstall upgrade.
		return false
	}
	type result struct{ ok bool }
	ch := make(chan result, len(ports))
	for _, port := range ports {
		go func(p string) {
			conn, err := net.DialTimeout("tcp", net.JoinHostPort(ip, p), 700*time.Millisecond)
			if err == nil {
				_ = conn.Close()
				ch <- result{ok: true}
				return
			}
			ch <- result{ok: false}
		}(port)
	}
	for i := 0; i < len(ports); i++ {
		if (<-ch).ok {
			return true
		}
	}
	return false
}

func (m *BrowserAIManager) markAgentUninstalledMissingEXE(ctx context.Context, agent *BrowserAIAgent) {
	// Guard EXE should NEVER be automatically marked as uninstalled.
	// Agents that miss heartbeats or go offline simply remain offline (Status: Active, IsOnline: false).
	// Uninstallation requires explicit authorized local uninstall or admin remote uninstall.
	if agent == nil {
		return
	}
	agent.IsOnline = false
}

// reconcileOfflineAgentIfGuardMissing preserves offline agents as offline (IsOnline = false).
// An installed agent is NEVER automatically converted to uninstalled.
func (m *BrowserAIManager) reconcileOfflineAgentIfGuardMissing(ctx context.Context, agent *BrowserAIAgent) {
	if m == nil || agent == nil {
		return
	}
	if strings.ToLower(strings.TrimSpace(agent.Status)) != AgentStatusActive || agent.IsOnline {
		return
	}
	agent.IsOnline = false
}

func (m *BrowserAIManager) ListAgents(ctx context.Context, status, search string, limit, offset int, agentType ...string) ([]BrowserAIAgent, int64, error) {
	var agents []BrowserAIAgent
	var total int64
	db := m.GetDB()
	if db == nil {
		return nil, 0, fmt.Errorf("browser AI database is not connected")
	}

	// Before listing: for every offline laptop, check network + EXE presence.
	m.ReconcileMissingGuardsForOfflineAgents(ctx)

	liveCutoff := time.Now().Add(-AgentHeartbeatLiveWindow)
	query := db.WithContext(ctx).Model(&BrowserAIAgent{})
	if status != "" && strings.ToLower(status) != "all" {
		st := strings.ToLower(status)
		if st == "active" {
			// ONLY agents actively running and heartbeating within live window are Active
			query = query.Where("LOWER(status) = ? AND last_seen_at >= ?", AgentStatusActive, liveCutoff)
		} else if st == "offline" {
			query = query.Where("LOWER(status) = ? AND (last_seen_at < ? OR last_seen_at IS NULL)", AgentStatusActive, liveCutoff)
		} else {
			query = query.Where("LOWER(status) = ?", st)
		}
	}
	typeFilter := ""
	if len(agentType) > 0 {
		typeFilter = strings.TrimSpace(agentType[0])
	}
	if typeFilter != "" && strings.ToLower(typeFilter) != "all" {
		query = query.Where("LOWER(agent_type) = ?", NormalizeBrowserAIAgentType(typeFilter))
	}
	if search != "" {
		s := "%" + strings.ToLower(search) + "%"
		query = query.Where(
			"LOWER(hostname) LIKE ? OR LOWER(username) LIKE ? OR LOWER(ip_address) LIKE ? OR LOWER(mac_address) LIKE ? OR LOWER(transport_name) LIKE ? OR LOWER(id) LIKE ? OR LOWER(agent_version) LIKE ? OR LOWER(agent_type) LIKE ?",
			s, s, s, s, s, s, s, s,
		)
	}
	if err := query.Count(&total).Error; err != nil {
		return nil, 0, err
	}
	if limit <= 0 {
		limit = 50
	}
	err := query.Order("last_seen_at DESC").Limit(limit).Offset(offset).Find(&agents).Error
	for i := range agents {
		markAgentUninstallKeyFlag(&agents[i])
		if agents[i].Status == AgentStatusActive && !agents[i].LastSeenAt.IsZero() && agents[i].LastSeenAt.After(liveCutoff) {
			agents[i].IsOnline = true
		} else {
			agents[i].IsOnline = false
		}
		m.reconcileOfflineAgentIfGuardMissing(ctx, &agents[i])
		if len(agents[i].ExtensionInstances) > 1 {
			hasConnected := make(map[string]bool)
			for _, inst := range agents[i].ExtensionInstances {
				b := strings.ToLower(strings.TrimSpace(inst.Browser))
				if strings.ToLower(strings.TrimSpace(inst.Status)) == "connected" {
					hasConnected[b] = true
				}
			}
			filtered := make(AgentExtensionInstances, 0, len(agents[i].ExtensionInstances))
			for _, inst := range agents[i].ExtensionInstances {
				b := strings.ToLower(strings.TrimSpace(inst.Browser))
				st := strings.ToLower(strings.TrimSpace(inst.Status))
				if hasConnected[b] && st == "uninstalled" {
					continue
				}
				filtered = append(filtered, inst)
			}
			agents[i].ExtensionInstances = filtered
		}
		for j := range agents[i].ExtensionInstances {
			inst := &agents[i].ExtensionInstances[j]
			if agents[i].Status == AgentStatusUninstalled || agents[i].UninstallRequested {
				inst.Status = "uninstalled"
			} else if !agents[i].IsOnline && inst.Status == "connected" {
				inst.Status = "installed" // Guard offline: last state unknown
			}
		}
		if agents[i].Status == AgentStatusUninstalled || agents[i].UninstallRequested {
			agents[i].ExtensionStatus = "uninstalled"
		} else {
			if !agents[i].IsOnline && agents[i].ExtensionStatus == "connected" {
				agents[i].ExtensionStatus = "installed"
			}
			if agents[i].ExtensionStatus == "" {
				agents[i].ExtensionStatus = "not_installed"
			}
		}
		if agents[i].ExtensionStatusStartedAt == nil || agents[i].ExtensionStatusStartedAt.IsZero() {
			if agents[i].ExtensionLastSeenAt != nil && !agents[i].ExtensionLastSeenAt.IsZero() {
				agents[i].ExtensionStatusStartedAt = agents[i].ExtensionLastSeenAt
			} else if !agents[i].LastSeenAt.IsZero() {
				agents[i].ExtensionStatusStartedAt = &agents[i].LastSeenAt
			}
		}
	}
	return agents, total, err
}

// ReconcileMissingGuardsForOfflineAgents ensures offline active agents have IsOnline = false.
// It never marks agents as uninstalled.
func (m *BrowserAIManager) ReconcileMissingGuardsForOfflineAgents(ctx context.Context) {
	db := m.GetDB()
	if db == nil {
		return
	}
	liveCutoff := time.Now().Add(-AgentHeartbeatLiveWindow)
	var stale []BrowserAIAgent
	_ = db.WithContext(ctx).
		Where("LOWER(status) = ? AND (last_seen_at IS NULL OR last_seen_at < ?)", AgentStatusActive, liveCutoff).
		Limit(100).
		Find(&stale).Error
	for i := range stale {
		stale[i].IsOnline = false
		m.reconcileOfflineAgentIfGuardMissing(ctx, &stale[i])
	}
}

func (m *BrowserAIManager) CountAgentsStatus(ctx context.Context, search string, agentType ...string) (active int64, uninstalled int64, paused int64, offline int64, err error) {
	db := m.GetDB()
	if db == nil {
		return 0, 0, 0, 0, nil
	}
	m.ReconcileMissingGuardsForOfflineAgents(ctx)
	buildBase := func() *gorm.DB {
		q := db.WithContext(ctx).Model(&BrowserAIAgent{})
		typeFilter := ""
		if len(agentType) > 0 {
			typeFilter = strings.TrimSpace(agentType[0])
		}
		if typeFilter != "" && strings.ToLower(typeFilter) != "all" {
			q = q.Where("LOWER(agent_type) = ?", NormalizeBrowserAIAgentType(typeFilter))
		}
		if search != "" {
			s := "%" + strings.ToLower(search) + "%"
			q = q.Where(
				"LOWER(hostname) LIKE ? OR LOWER(username) LIKE ? OR LOWER(ip_address) LIKE ? OR LOWER(mac_address) LIKE ? OR LOWER(transport_name) LIKE ? OR LOWER(id) LIKE ? OR LOWER(agent_version) LIKE ? OR LOWER(agent_type) LIKE ?",
				s, s, s, s, s, s, s, s,
			)
		}
		return q
	}
	liveCutoff := time.Now().Add(-AgentHeartbeatLiveWindow)
	// Only count agents that are currently live on employee machines (heartbeat within 2 min) as Active
	_ = buildBase().Where("LOWER(status) = ? AND last_seen_at >= ?", AgentStatusActive, liveCutoff).Count(&active).Error
	_ = buildBase().Where("LOWER(status) = ? AND (last_seen_at < ? OR last_seen_at IS NULL)", AgentStatusActive, liveCutoff).Count(&offline).Error
	_ = buildBase().Where("LOWER(status) = ?", AgentStatusPaused).Count(&paused).Error
	_ = buildBase().Where("LOWER(status) = ?", AgentStatusUninstalled).Count(&uninstalled).Error
	return active, uninstalled, paused, offline, nil
}

func (m *BrowserAIManager) GetAgent(ctx context.Context, agentID string) (*BrowserAIAgent, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	var agent BrowserAIAgent
	if err := db.WithContext(ctx).Where("id = ?", strings.TrimSpace(agentID)).First(&agent).Error; err != nil {
		return nil, err
	}
	markAgentUninstallKeyFlag(&agent)
	liveCutoff := time.Now().Add(-AgentHeartbeatLiveWindow)
	agent.IsOnline = agent.Status == AgentStatusActive && !agent.LastSeenAt.IsZero() && agent.LastSeenAt.After(liveCutoff)
	m.reconcileOfflineAgentIfGuardMissing(ctx, &agent)
	if agent.Status == AgentStatusUninstalled || agent.UninstallRequested {
		agent.ExtensionStatus = "uninstalled"
	} else {
		if !agent.IsOnline && agent.ExtensionStatus == "connected" {
			agent.ExtensionStatus = "installed"
		}
		if agent.ExtensionStatus == "" {
			agent.ExtensionStatus = "not_installed"
		}
	}
	return &agent, nil
}

// AgentSeenEmail is one address tied to a Guard laptop (contact / directory / AI session).
type AgentSeenEmail struct {
	Email string `json:"email"`
	// Primary: Guard user / contact email selected for this agent (Agents Email column).
	// All other known addresses are secondary.
	Primary    bool   `json:"primary"`
	Source     string `json:"source"` // contact | directory | prompt | ai_session
	Platform   string `json:"platform,omitempty"`
	LastSeenAt string `json:"last_seen_at,omitempty"`
}

func looksLikeEmailAddr(s string) bool {
	s = strings.TrimSpace(strings.ToLower(s))
	if s == "" || strings.ContainsAny(s, " \t\r\n") {
		return false
	}
	at := strings.IndexByte(s, '@')
	if at <= 0 || at >= len(s)-3 {
		return false
	}
	return strings.Contains(s[at+1:], ".")
}

func normalizeSeenEmail(s string) string {
	return strings.TrimSpace(strings.ToLower(s))
}

// GetAgentEmails returns unique email IDs for this Guard: contact, AD/UPN, and
// addresses observed on Prompt Logs (metadata / AD UPN on rows).
func (m *BrowserAIManager) GetAgentEmails(ctx context.Context, agentID string) ([]AgentSeenEmail, error) {
	agent, err := m.GetAgent(ctx, agentID)
	if err != nil {
		return nil, err
	}
	type acc struct {
		email    string
		source   string
		platform string
		last     time.Time
	}
	byEmail := map[string]*acc{}
	add := func(email, source, platform string, when time.Time) {
		email = normalizeSeenEmail(email)
		if !looksLikeEmailAddr(email) {
			return
		}
		cur, ok := byEmail[email]
		if !ok {
			byEmail[email] = &acc{email: email, source: source, platform: platform, last: when}
			return
		}
		// Prefer contact > directory > browser_profile > prompt/ai for stable source label.
		rank := map[string]int{"contact": 4, "directory": 3, "browser_profile": 2, "ai_session": 1, "prompt": 1}
		if rank[source] > rank[cur.source] {
			cur.source = source
		}
		if platform != "" && cur.platform == "" {
			cur.platform = platform
		}
		if when.After(cur.last) {
			cur.last = when
			if platform != "" {
				cur.platform = platform
			}
		}
	}

	now := time.Now()
	add(agent.ContactEmail, "contact", "", agent.UpdatedAt)
	if agent.UpdatedAt.IsZero() {
		add(agent.ContactEmail, "contact", "", now)
	}
	add(agent.ADUpn, "directory", "", agent.LastSeenAt)
	add(agent.Username, "directory", "", agent.LastSeenAt)
	add(agent.DomainUser, "directory", "", agent.LastSeenAt)

	// Extension / desktop-scraped emails (Chrome profile + AI login + heartbeat).
	for _, se := range agent.SeenAIEmails {
		when := now
		if t, err := time.Parse(time.RFC3339, strings.TrimSpace(se.LastSeenAt)); err == nil {
			when = t
		} else if t, err := time.Parse(time.RFC3339Nano, strings.TrimSpace(se.LastSeenAt)); err == nil {
			when = t
		}
		src := "ai_session"
		plat := strings.TrimSpace(strings.ToLower(se.Platform))
		if plat == "browser_profile" || plat == "chrome_profile" || plat == "google_account" {
			src = "browser_profile"
		}
		add(se.Email, src, se.Platform, when)
	}

	db := m.GetDB()
	if db != nil {
		var rows []BrowserAILog
		_ = db.WithContext(ctx).
			Select("timestamp", "platform", "ad_upn", "domain_user", "metadata").
			Where("agent_id = ?", strings.TrimSpace(agentID)).
			Order("timestamp DESC").
			Limit(500).
			Find(&rows).Error
		for _, row := range rows {
			add(row.ADUpn, "prompt", row.Platform, row.Timestamp)
			add(row.DomainUser, "prompt", row.Platform, row.Timestamp)
			if strings.TrimSpace(row.Metadata) == "" {
				continue
			}
			var meta map[string]any
			if json.Unmarshal([]byte(row.Metadata), &meta) != nil || meta == nil {
				continue
			}
			for _, key := range []string{"user_email", "email", "account_email", "ai_email"} {
				if v, ok := meta[key].(string); ok {
					add(v, "ai_session", row.Platform, row.Timestamp)
				}
			}
		}
	}

	primary := normalizeSeenEmail(AgentDisplayEmail(*agent))
	if !looksLikeEmailAddr(primary) {
		primary = ""
	}
	// Ensure the selected Guard user email always appears, even with no prompt history.
	if primary != "" {
		if _, ok := byEmail[primary]; !ok {
			add(primary, "contact", "", agent.UpdatedAt)
		}
	}

	out := make([]AgentSeenEmail, 0, len(byEmail))
	for _, a := range byEmail {
		item := AgentSeenEmail{
			Email:    a.email,
			Primary:  primary != "" && a.email == primary,
			Source:   a.source,
			Platform: a.platform,
		}
		if item.Primary {
			item.Source = "contact"
		}
		if !a.last.IsZero() {
			item.LastSeenAt = a.last.UTC().Format(time.RFC3339)
		}
		out = append(out, item)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Primary != out[j].Primary {
			return out[i].Primary
		}
		if out[i].Source != out[j].Source {
			rank := map[string]int{"contact": 0, "directory": 1, "browser_profile": 2, "ai_session": 3, "prompt": 4}
			return rank[out[i].Source] < rank[out[j].Source]
		}
		return out[i].Email < out[j].Email
	})
	return out, nil
}

func (m *BrowserAIManager) RecordAgentTamper(ctx context.Context, agentID, detail string) error {
	db := m.GetDB()
	if db == nil || strings.TrimSpace(agentID) == "" {
		return nil
	}
	now := time.Now()
	agentID = strings.TrimSpace(agentID)
	res := db.WithContext(ctx).Model(&BrowserAIAgent{}).
		Where("id = ?", agentID).
		Updates(map[string]any{
			"health_status": "tampered",
			"health_detail": detail,
			"updated_at":    now,
		})
	if res.Error != nil {
		return res.Error
	}
	if res.RowsAffected == 0 {
		agent := BrowserAIAgent{
			ID:           agentID,
			HealthStatus: "tampered",
			HealthDetail: detail,
			Status:       AgentStatusActive,
			CreatedAt:    now,
			UpdatedAt:    now,
			LastSeenAt:   now,
			InstalledAt:  now,
		}
		return db.WithContext(ctx).Create(&agent).Error
	}
	return nil
}

func (m *BrowserAIManager) ClearAgentTamper(ctx context.Context, agentID string) error {
	db := m.GetDB()
	if db == nil || strings.TrimSpace(agentID) == "" {
		return nil
	}
	now := time.Now()
	return db.WithContext(ctx).Model(&BrowserAIAgent{}).
		Where("id = ?", strings.TrimSpace(agentID)).
		Updates(map[string]any{
			"status":        AgentStatusActive,
			"health_status": "ok",
			"health_detail": "Tamper alert resolved by administrator",
			"updated_at":    now,
		}).Error
}

func (m *BrowserAIManager) MarkAgentUninstalled(ctx context.Context, agentID string) (*BrowserAIAgent, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	agentID = strings.TrimSpace(agentID)
	if agentID == "" {
		return nil, fmt.Errorf("agent id is required")
	}
	now := time.Now()
	var agent BrowserAIAgent
	err := db.WithContext(ctx).Where("id = ?", agentID).First(&agent).Error
	if err != nil {
		// Never registered / heartbeat never landed — still record uninstall so Windows setup can finish.
		agent = BrowserAIAgent{
			ID:                       agentID,
			Status:                   AgentStatusUninstalled,
			ExtensionStatus:          "uninstalled",
			ExtensionStatusStartedAt: &now,
			UninstallRequested:       false,
			HealthStatus:             "ok",
			HealthDetail:             "Website Uninstall",
			LastSeenAt:               now,
			InstalledAt:              now,
			UninstalledAt:            &now,
			CreatedAt:                now,
			UpdatedAt:                now,
		}
		if createErr := db.WithContext(ctx).Create(&agent).Error; createErr != nil {
			return nil, createErr
		}
		_ = recordAgentExtensionStatus(ctx, db, agent.ID, "uninstalled", now)
		return &agent, nil
	}
	agent.Status = AgentStatusUninstalled
	agent.UninstallRequested = false
	agent.UninstalledAt = &now
	agent.UpdatedAt = now
	agent.ExtensionStatus = "uninstalled"
	agent.ExtensionStatusStartedAt = &now
	// Authorized website/key uninstall must not stay under Tampered badge priority.
	agent.HealthStatus = "ok"
	agent.HealthDetail = "Website Uninstall"
	if err := db.WithContext(ctx).Save(&agent).Error; err != nil {
		return nil, err
	}
	_ = recordAgentExtensionStatus(ctx, db, agent.ID, "uninstalled", now)
	return &agent, nil
}

func (m *BrowserAIManager) RequestRemoteUninstall(ctx context.Context, agentID string) (*BrowserAIAgent, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	agentID = strings.TrimSpace(agentID)
	if agentID == "" {
		return nil, fmt.Errorf("agent id is required")
	}
	var agent BrowserAIAgent
	if err := db.WithContext(ctx).Where("id = ?", agentID).First(&agent).Error; err != nil {
		return nil, fmt.Errorf("agent not found")
	}
	now := time.Now()
	if agent.Status == AgentStatusUninstalled {
		if agent.ExtensionStatus != "uninstalled" {
			agent.ExtensionStatus = "uninstalled"
			agent.ExtensionStatusStartedAt = &now
			_ = db.WithContext(ctx).Model(&BrowserAIAgent{}).Where("id = ?", agentID).Updates(map[string]any{
				"extension_status":            "uninstalled",
				"extension_status_started_at": &now,
				"updated_at":                  now,
			}).Error
			_ = recordAgentExtensionStatus(ctx, db, agent.ID, "uninstalled", now)
		}
		return &agent, nil
	}
	// Always pending until Guard acks — never mark Uninstalled while the EXE may
	// still be running. Offline agents used to flip straight to Uninstalled, then a
	// later heartbeat resurrected them (or raced into a wipe). Pending sticks until
	// uninstall-ack; frequent offline must never look like / become auto-uninstall.
	agent.UninstallRequested = true
	agent.Status = AgentStatusUninstallPending
	agent.UpdatedAt = now
	if err := db.WithContext(ctx).Save(&agent).Error; err != nil {
		return nil, err
	}
	return &agent, nil
}

func (m *BrowserAIManager) AckRemoteUninstall(ctx context.Context, agentID string) (*BrowserAIAgent, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	agentID = strings.TrimSpace(agentID)
	if agentID == "" {
		return nil, fmt.Errorf("agent id is required")
	}
	var agent BrowserAIAgent
	if err := db.WithContext(ctx).Where("id = ?", agentID).First(&agent).Error; err != nil {
		return nil, fmt.Errorf("agent not found")
	}
	now := time.Now()
	// Idempotent: already Website Uninstall → clear any stale Tampered health and return.
	if agent.Status == AgentStatusUninstalled && !agent.UninstallRequested {
		agent.HealthStatus = "ok"
		agent.HealthDetail = "Website Uninstall"
		agent.UpdatedAt = now
		_ = db.WithContext(ctx).Save(&agent).Error
		return &agent, nil
	}
	if !agent.UninstallRequested && agent.Status != AgentStatusUninstallPending {
		return nil, fmt.Errorf("remote uninstall was not requested")
	}
	agent.Status = AgentStatusUninstalled
	agent.UninstallRequested = false
	agent.UninstalledAt = &now
	agent.UpdatedAt = now
	agent.ExtensionStatus = "uninstalled"
	agent.ExtensionStatusStartedAt = &now
	// Authorized website uninstall must not stay under Tampered badge priority.
	agent.HealthStatus = "ok"
	agent.HealthDetail = "Website Uninstall"
	if err := db.WithContext(ctx).Save(&agent).Error; err != nil {
		return nil, err
	}
	_ = recordAgentExtensionStatus(ctx, db, agent.ID, "uninstalled", now)
	return &agent, nil
}

func (m *BrowserAIManager) PauseAgent(ctx context.Context, agentID string) (*BrowserAIAgent, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	agentID = strings.TrimSpace(agentID)
	if agentID == "" {
		return nil, fmt.Errorf("agent id is required")
	}
	var agent BrowserAIAgent
	if err := db.WithContext(ctx).Where("id = ?", agentID).First(&agent).Error; err != nil {
		return nil, fmt.Errorf("agent not found")
	}
	if agent.Status == AgentStatusUninstalled {
		return nil, fmt.Errorf("cannot pause an uninstalled agent")
	}
	now := time.Now()
	agent.Status = AgentStatusPaused
	agent.UpdatedAt = now
	if err := db.WithContext(ctx).Save(&agent).Error; err != nil {
		return nil, err
	}
	return &agent, nil
}

func (m *BrowserAIManager) ResumeAgent(ctx context.Context, agentID string) (*BrowserAIAgent, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	agentID = strings.TrimSpace(agentID)
	if agentID == "" {
		return nil, fmt.Errorf("agent id is required")
	}
	var agent BrowserAIAgent
	if err := db.WithContext(ctx).Where("id = ?", agentID).First(&agent).Error; err != nil {
		return nil, fmt.Errorf("agent not found")
	}

	// If resuming from paused or uninstalled, verify active seat quota
	if agent.Status != AgentStatusActive {
		if quotaErr := m.CheckSeatQuotaEnforcement(ctx, agent.ID, agent.Hostname, agent.MacAddress); quotaErr != nil {
			return nil, quotaErr
		}
	}

	now := time.Now()
	agent.Status = AgentStatusActive
	agent.UninstallRequested = false
	agent.UninstalledAt = nil
	agent.UpdatedAt = now
	if err := db.WithContext(ctx).Save(&agent).Error; err != nil {
		return nil, err
	}
	return &agent, nil
}

func (m *BrowserAIManager) AllowReinstallAgent(ctx context.Context, agentID string) (*BrowserAIAgent, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	agentID = strings.TrimSpace(agentID)
	if agentID == "" {
		return nil, fmt.Errorf("agent id is required")
	}
	var agent BrowserAIAgent
	if err := db.WithContext(ctx).Where("id = ?", agentID).First(&agent).Error; err != nil {
		return nil, fmt.Errorf("agent not found")
	}
	if quotaErr := m.CheckSeatQuotaEnforcement(ctx, agent.ID, agent.Hostname, agent.MacAddress); quotaErr != nil {
		return nil, quotaErr
	}
	now := time.Now()
	agent.Status = AgentStatusActive
	agent.UninstallRequested = false
	agent.UninstalledAt = nil
	agent.UpdatedAt = now
	if err := db.WithContext(ctx).Save(&agent).Error; err != nil {
		return nil, err
	}
	return &agent, nil
}

func (m *BrowserAIManager) DeleteAgents(ctx context.Context, ids []string) (int64, error) {
	db := m.GetDB()
	if db == nil {
		return 0, fmt.Errorf("database not initialized")
	}
	unique := make([]string, 0, len(ids))
	seen := make(map[string]struct{}, len(ids))
	for _, id := range ids {
		id = strings.TrimSpace(id)
		if id == "" {
			continue
		}
		if _, ok := seen[id]; ok {
			continue
		}
		seen[id] = struct{}{}
		unique = append(unique, id)
	}
	if len(unique) == 0 {
		return 0, fmt.Errorf("at least one agent id is required")
	}
	var deleted int64
	err := db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		// Drop dependent audit/log rows first so agent_id FKs (logical) don't orphan.
		if tx.Migrator().HasTable(&BrowserAILog{}) {
			if err := tx.Where("agent_id IN ?", unique).Delete(&BrowserAILog{}).Error; err != nil {
				return fmt.Errorf("delete agent prompt logs: %w", err)
			}
		}
		if tx.Migrator().HasTable(&BrowserAISearchLog{}) {
			if err := tx.Where("agent_id IN ?", unique).Delete(&BrowserAISearchLog{}).Error; err != nil {
				return fmt.Errorf("delete agent search logs: %w", err)
			}
		}
		if tx.Migrator().HasTable(&BrowserAIAgentExtensionStatusEvent{}) {
			if err := tx.Where("agent_id IN ?", unique).Delete(&BrowserAIAgentExtensionStatusEvent{}).Error; err != nil {
				return fmt.Errorf("delete agent extension history: %w", err)
			}
		}
		if tx.Migrator().HasTable(&BrowserAIWarningEmailLog{}) {
			if err := tx.Where("agent_id IN ?", unique).Delete(&BrowserAIWarningEmailLog{}).Error; err != nil {
				return fmt.Errorf("delete agent warning emails: %w", err)
			}
		}
		result := tx.Where("id IN ?", unique).Delete(&BrowserAIAgent{})
		if result.Error != nil {
			return result.Error
		}
		deleted = result.RowsAffected
		return nil
	})
	return deleted, err
}

func preferEmail(primary, fallback string) string {
	for _, s := range []string{strings.TrimSpace(primary), strings.TrimSpace(fallback)} {
		if s != "" && strings.Contains(s, "@") {
			return s
		}
	}
	return strings.TrimSpace(primary)
}

// RecordWarningEmail persists a Guard Insights / Agents warning email audit row.
func (m *BrowserAIManager) RecordWarningEmail(ctx context.Context, entry *BrowserAIWarningEmailLog) error {
	db := m.GetDB()
	if db == nil || entry == nil {
		return nil
	}
	if entry.ID == "" {
		entry.ID = uuid.New().String()
	}
	if entry.SentAt.IsZero() {
		entry.SentAt = time.Now()
	}
	if entry.CreatedAt.IsZero() {
		entry.CreatedAt = entry.SentAt
	}
	if entry.Status == "" {
		entry.Status = "sent"
	}
	return db.WithContext(ctx).Create(entry).Error
}

// UpdateAgentContactEmail is the admin save: sets (or clears, with "") the warning-mail
// address and pins it so heartbeats / later warning mails never overwrite it.
func (m *BrowserAIManager) UpdateAgentContactEmail(ctx context.Context, agentID, email string) (*BrowserAIAgent, error) {
	return m.setAgentContactEmail(ctx, agentID, email, true)
}

// RememberAgentContactEmail fills the address used for a warning mail only when the
// admin has not pinned one.
func (m *BrowserAIManager) RememberAgentContactEmail(ctx context.Context, agentID, email string) (*BrowserAIAgent, error) {
	return m.setAgentContactEmail(ctx, agentID, email, false)
}

func (m *BrowserAIManager) setAgentContactEmail(ctx context.Context, agentID, email string, pin bool) (*BrowserAIAgent, error) {
	db := m.GetDB()
	if db == nil {
		return nil, fmt.Errorf("database not initialized")
	}
	agentID = strings.TrimSpace(agentID)
	if agentID == "" {
		return nil, fmt.Errorf("agent id is required")
	}
	email = strings.TrimSpace(email)
	if email != "" && (!strings.Contains(email, "@") || strings.ContainsAny(email, " ,;")) {
		return nil, fmt.Errorf("invalid email address")
	}
	var agent BrowserAIAgent
	if err := db.WithContext(ctx).Where("id = ?", agentID).First(&agent).Error; err != nil {
		return nil, fmt.Errorf("agent not found")
	}
	if !pin && agent.ContactEmailPinned {
		return &agent, nil
	}
	agent.ContactEmail = email
	if pin {
		agent.ContactEmailPinned = true
	}
	agent.UpdatedAt = time.Now()
	if err := db.WithContext(ctx).Model(&BrowserAIAgent{}).Where("id = ?", agent.ID).Updates(map[string]any{
		"contact_email":        agent.ContactEmail,
		"contact_email_pinned": agent.ContactEmailPinned,
		"updated_at":           agent.UpdatedAt,
	}).Error; err != nil {
		return nil, err
	}
	markAgentUninstallKeyFlag(&agent)
	return &agent, nil
}

// GetAgentInsightStats returns full-DB action totals per agent_id for Guard Insights.
func (m *BrowserAIManager) GetAgentInsightStats(ctx context.Context) ([]BrowserAIAgentInsightStats, map[string]int64, error) {
	out := []BrowserAIAgentInsightStats{}
	totals := map[string]int64{
		"allowed": 0,
		"blocked": 0,
		"warn":    0,
		"redact":  0,
		"other":   0,
		"total":   0,
	}
	db := m.GetDB()
	if db == nil {
		return out, totals, nil
	}

	type row struct {
		AgentID       string
		AgentHostname string
		ClientIP      string
		Action        string
		Count         int64
	}
	var rows []row
	// Rows without agent_id (proxy / older agents) are attributed by hostname, then client IP.
	err := db.WithContext(ctx).Model(&BrowserAILog{}).
		Select("COALESCE(agent_id, '') as agent_id, COALESCE(agent_hostname, '') as agent_hostname, COALESCE(client_ip, '') as client_ip, LOWER(action) as action, COUNT(*) as count").
		Group("COALESCE(agent_id, ''), COALESCE(agent_hostname, ''), COALESCE(client_ip, ''), LOWER(action)").
		Scan(&rows).Error
	if err != nil {
		return out, totals, err
	}

	type agentKey struct {
		ID        string
		Hostname  string
		IPAddress string
	}
	var agents []agentKey
	_ = db.WithContext(ctx).Model(&BrowserAIAgent{}).Select("id", "hostname", "ip_address").Find(&agents).Error
	idByHost := map[string]string{}
	idByIP := map[string]string{}
	for _, a := range agents {
		if h := strings.ToLower(strings.TrimSpace(a.Hostname)); h != "" {
			idByHost[h] = a.ID
		}
		if ip := strings.TrimSpace(a.IPAddress); ip != "" && ip != "127.0.0.1" && ip != "::1" {
			idByIP[ip] = a.ID
		}
	}

	byAgent := map[string]*BrowserAIAgentInsightStats{}
	for _, r := range rows {
		id := strings.TrimSpace(r.AgentID)
		if id == "" {
			host := strings.ToLower(strings.TrimSpace(r.AgentHostname))
			ip := strings.TrimSpace(r.ClientIP)
			switch {
			case host != "" && idByHost[host] != "":
				id = idByHost[host]
			case ip != "" && idByIP[ip] != "":
				id = idByIP[ip]
			case host != "":
				id = "host:" + host
			case ip != "":
				id = "ip:" + ip
			default:
				continue
			}
		}
		st, ok := byAgent[id]
		if !ok {
			st = &BrowserAIAgentInsightStats{AgentID: id}
			byAgent[id] = st
		}
		act := strings.ToLower(strings.TrimSpace(r.Action))
		switch {
		case strings.Contains(act, "block") || act == "verification failed":
			st.BlockedCount += r.Count
			totals["blocked"] += r.Count
		case strings.Contains(act, "redact"):
			st.RedactCount += r.Count
			totals["redact"] += r.Count
		case strings.Contains(act, "warn"):
			st.WarnCount += r.Count
			totals["warn"] += r.Count
		case act == "allowed" || act == "allow" || act == "":
			st.AllowedCount += r.Count
			totals["allowed"] += r.Count
		default:
			// Bot Answered and other non-verdict outcomes: counted in totals only.
			st.OtherCount += r.Count
			totals["other"] += r.Count
		}
		st.TotalCount += r.Count
		totals["total"] += r.Count
	}

	out = make([]BrowserAIAgentInsightStats, 0, len(byAgent))
	for _, st := range byAgent {
		out = append(out, *st)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].TotalCount == out[j].TotalCount {
			return out[i].AgentID < out[j].AgentID
		}
		return out[i].TotalCount > out[j].TotalCount
	})
	return out, totals, nil
}
