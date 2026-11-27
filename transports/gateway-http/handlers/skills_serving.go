package handlers

import (
	"archive/zip"
	"bufio"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"path"
	"sort"
	"strings"
	"time"

	"github.com/fasthttp/router"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/configstore/tables"
	"github.com/gateway/gateway/framework/objectstore"
	billy "github.com/go-git/go-billy/v5"
	"github.com/go-git/go-billy/v5/memfs"
	git "github.com/go-git/go-git/v5"
	"github.com/go-git/go-git/v5/plumbing"
	"github.com/go-git/go-git/v5/plumbing/object"
	"github.com/go-git/go-git/v5/storage/memory"
	"github.com/valyala/fasthttp"
	"golang.org/x/text/cases"
	"golang.org/x/text/language"
)

// CheckGitAvailability reports that marketplace git clone is available.
// Serving is done in-process, so a system git binary is not required.
func CheckGitAvailability() bool {
	return true
}

// maxSkillGitRepoSize caps assembled git repo payloads before they are materialized into memfs.
const maxSkillGitRepoSize = 500 * 1024 * 1024 // 500 MB

// skillURLClient is a dedicated HTTP client for fetching URL-sourced skill content.
// Uses a custom transport that blocks connections to private/loopback IPs to prevent SSRF.
var skillURLClient = &http.Client{
	Timeout: 15 * time.Second,
	Transport: &http.Transport{
		DialContext: ssrfSafeDialContext,
	},
}

// ssrfSafeDialContext wraps the default dialer to reject connections to private,
// loopback, and link-local IP addresses. This prevents SSRF attacks where an
// admin-configured source_url points to internal infrastructure.
func ssrfSafeDialContext(ctx context.Context, network, addr string) (net.Conn, error) {
	host, port, err := net.SplitHostPort(addr)
	if err != nil {
		return nil, fmt.Errorf("invalid address %s: %w", addr, err)
	}

	ips, err := net.DefaultResolver.LookupIPAddr(ctx, host)
	if err != nil {
		return nil, fmt.Errorf("DNS lookup failed for %s: %w", host, err)
	}

	for _, ip := range ips {
		if isPrivateIP(ip.IP) {
			return nil, fmt.Errorf("blocked connection to private/loopback IP %s (host: %s)", ip.IP, host)
		}
	}

	// All IPs are public; dial one of the already-resolved IPs directly to
	// prevent DNS rebinding attacks where a second resolution returns a
	// different (private) IP.
	return (&net.Dialer{Timeout: 10 * time.Second}).DialContext(ctx, network, net.JoinHostPort(ips[0].IP.String(), port))
}

// isPrivateIP returns true for loopback, private, link-local, unspecified, and multicast addresses.
func isPrivateIP(ip net.IP) bool {
	return ip.IsLoopback() || ip.IsPrivate() || ip.IsLinkLocalUnicast() || ip.IsLinkLocalMulticast() || ip.IsUnspecified() || ip.IsMulticast()
}

// fetchURLSafe fetches content from a URL with SSRF protection, timeout, and size cap.
// Used by both serveSkillFile and fetchFileContentForArchive.
func fetchURLSafe(ctx context.Context, rawURL string) ([]byte, error) {
	parsed, err := url.Parse(rawURL)
	if err != nil {
		return nil, fmt.Errorf("invalid URL: %w", err)
	}
	if parsed.Scheme != "http" && parsed.Scheme != "https" {
		return nil, fmt.Errorf("blocked non-HTTP(S) scheme: %s", parsed.Scheme)
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
	if err != nil {
		return nil, fmt.Errorf("create request: %w", err)
	}
	resp, err := skillURLClient.Do(req)
	if err != nil {
		return nil, fmt.Errorf("fetch: %w", err)
	}
	defer resp.Body.Close()

	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return nil, fmt.Errorf("URL returned status %d", resp.StatusCode)
	}

	limited := io.LimitReader(resp.Body, configstore.MaxSkillFileContentSize+1)
	data, err := io.ReadAll(limited)
	if err != nil {
		return nil, fmt.Errorf("read response: %w", err)
	}
	if int64(len(data)) > configstore.MaxSkillFileContentSize {
		return nil, fmt.Errorf("response exceeds %d MB size limit", configstore.MaxSkillFileContentSize/(1024*1024))
	}
	return data, nil
}

// ============================================================================
// SkillsServingHandler — public (no auth) marketplace and download endpoints
// ============================================================================

// SkillsServingHandler serves skill marketplace catalogs, plugin manifests,
// composed SKILL.md files, individual file content, and zip archives.
// All routes are public — intentionally NOT wrapped with auth middlewares.
type SkillsServingHandler struct {
	store       configstore.ConfigStore
	objectStore objectstore.ObjectStore // nullable — may not be configured
}

// NewSkillsServingHandler creates a new SkillsServingHandler.
// Returns nil if store is nil.
func NewSkillsServingHandler(store configstore.ConfigStore, objectStore objectstore.ObjectStore) *SkillsServingHandler {
	if store == nil {
		return nil
	}
	return &SkillsServingHandler{store: store, objectStore: objectStore}
}

// RegisterRoutes registers public serving endpoints.
// These routes are intentionally NOT wrapped with auth middlewares — marketplace
// URLs cannot carry credentials securely.
func (h *SkillsServingHandler) RegisterRoutes(r *router.Router, middlewares ...schemas.GatewayHTTPMiddleware) {
	// Claude Code and Codex clone these URLs over git smart HTTP. The protocol
	// is served in-process, so the routes stay up without a system git binary.
	r.GET("/api/skills/serve/claude-code/.claude-plugin/marketplace.json", h.claudeCodeMarketplace)

	// Codex marketplace — Codex expects .agents/plugins/marketplace.json
	r.GET("/api/skills/serve/codex/.agents/plugins/marketplace.json", h.codexMarketplace)
	// Codex marketplace git routes (Codex clones the marketplace URL itself)
	codexMktBase := "/api/skills/serve/codex"
	r.GET(codexMktBase+"/info/refs", h.codexMarketplaceGit())
	r.POST(codexMktBase+"/git-upload-pack", h.codexMarketplaceGit())

	// Cursor marketplace — one git repo with .cursor-plugin/marketplace.json
	// and a directory per plugin. Cursor reads skills from those directories.
	r.GET("/api/skills/serve/cursor/.cursor-plugin/marketplace.json", h.cursorMarketplace)
	cursorMktBase := "/api/skills/serve/cursor"
	r.GET(cursorMktBase+"/info/refs", h.cursorMarketplaceGit())
	r.POST(cursorMktBase+"/git-upload-pack", h.cursorMarketplaceGit())

	for _, harness := range configstore.SkillHarnessNames {
		h.registerGitRoutes(r, harness)
	}

	// Generic download (always available, no git required)
	r.GET("/api/skills/serve/all/download.zip", h.allSkillsZipDownload)
	r.GET("/api/skills/serve/{skill-name}/download.zip", h.genericZipDownload)
	r.GET("/api/skills/serve/{skill-name}/files/{filepath:*}", h.genericFileDownload)
}

// pluginNamePrefix is prepended to all skill names when exposed as marketplace plugins.
const pluginNamePrefix = "gateway-"

// allSkillsPluginName is the name of the bundled "all skills" plugin.
const allSkillsPluginName = pluginNamePrefix + "all-skills"

// ============================================================================
// Marketplace JSON generation
// ============================================================================

// claudeCodeMarketplace generates GET /api/skills/serve/claude-code/.claude-plugin/marketplace.json
func (h *SkillsServingHandler) claudeCodeMarketplace(ctx *fasthttp.RequestCtx) {
	skills, err := h.listAllSkills(ctx)
	if err != nil {
		return
	}

	allSkillsVersion := "0.0.0"
	if len(skills) > 0 {
		allSkillsVersion, err = h.store.GetAllSkillsVersion(ctx)
		if err != nil {
			logger.Error("all-skills: failed to get version: %v", err)
			SendError(ctx, fasthttp.StatusInternalServerError, "failed to get all-skills version")
			return
		}
	}

	baseURL := h.resolveBaseURL(ctx)
	plugins := make([]map[string]any, 0, len(skills)+1)
	for _, skillSummary := range skills {
		plugins = append(plugins, map[string]any{
			"name":        pluginNamePrefix + skillSummary.Name,
			"description": skillSummary.Description,
			"version":     skillSummary.LatestVersion,
			"source": map[string]any{
				"source": "url",
				"url":    baseURL + "/api/skills/serve/claude-code/plugins/" + pluginNamePrefix + skillSummary.Name,
			},
		})
	}
	// Bundled "all skills" plugin
	if len(skills) > 0 {
		plugins = append(plugins, map[string]any{
			"name":        allSkillsPluginName,
			"description": "All Gateway skills bundled in a single plugin.",
			"version":     allSkillsVersion,
			"source": map[string]any{
				"source": "url",
				"url":    baseURL + "/api/skills/serve/claude-code/plugins/" + allSkillsPluginName,
			},
		})
	}

	result := map[string]any{
		"name": "gateway-skills",
		"owner": map[string]any{
			"name": "Gateway",
		},
		"plugins": plugins,
	}

	SendJSON(ctx, result)
}

// codexMarketplace generates GET /api/skills/serve/codex/.codex-plugin/marketplace.json
func (h *SkillsServingHandler) codexMarketplace(ctx *fasthttp.RequestCtx) {
	marketplaceJSON, err := h.buildCodexMarketplaceJSON(ctx)
	if err != nil {
		return // error already sent
	}
	ctx.SetContentType("application/json")
	ctx.SetStatusCode(fasthttp.StatusOK)
	ctx.SetBody(marketplaceJSON)
}

// buildCodexMarketplaceJSON builds the Codex marketplace JSON bytes.
// Shared by both the plain HTTP endpoint and the git-clone endpoint.
func (h *SkillsServingHandler) buildCodexMarketplaceJSON(ctx *fasthttp.RequestCtx) ([]byte, error) {
	skills, err := h.listAllSkills(ctx)
	if err != nil {
		return nil, err
	}

	allSkillsVersion := "0.0.0"
	if len(skills) > 0 {
		allSkillsVersion, err = h.store.GetAllSkillsVersion(ctx)
		if err != nil {
			logger.Error("all-skills: failed to get version: %v", err)
			SendError(ctx, fasthttp.StatusInternalServerError, "failed to get all-skills version")
			return nil, err
		}
	}

	baseURL := h.resolveBaseURL(ctx)
	plugins := make([]map[string]any, 0, len(skills)+1)
	for _, skillSummary := range skills {
		plugins = append(plugins, map[string]any{
			"name":        pluginNamePrefix + skillSummary.Name,
			"description": skillSummary.Description,
			"version":     skillSummary.LatestVersion,
			"source": map[string]any{
				"source": "url",
				"url":    baseURL + "/api/skills/serve/codex/plugins/" + pluginNamePrefix + skillSummary.Name,
			},
			"policy": map[string]any{
				"installation":   "AVAILABLE",
				"authentication": "ON_INSTALL",
			},
			"category": "Productivity",
		})
	}
	// Bundled "all skills" plugin
	if len(skills) > 0 {
		plugins = append(plugins, map[string]any{
			"name":        allSkillsPluginName,
			"description": "All Gateway skills bundled in a single plugin.",
			"version":     allSkillsVersion,
			"source": map[string]any{
				"source": "url",
				"url":    baseURL + "/api/skills/serve/codex/plugins/" + allSkillsPluginName,
			},
			"policy": map[string]any{
				"installation":   "AVAILABLE",
				"authentication": "ON_INSTALL",
			},
			"category": "Productivity",
		})
	}

	result := map[string]any{
		"name": "gateway-skills",
		"interface": map[string]any{
			"displayName": "Gateway Skills",
		},
		"plugins": plugins,
	}

	return json.MarshalIndent(result, "", "  ")
}

// cursorMarketplace generates GET /api/skills/serve/cursor/.cursor-plugin/marketplace.json
func (h *SkillsServingHandler) cursorMarketplace(ctx *fasthttp.RequestCtx) {
	marketplaceJSON, err := h.buildCursorMarketplaceJSON(ctx)
	if err != nil {
		return
	}
	ctx.SetContentType("application/json")
	ctx.SetStatusCode(fasthttp.StatusOK)
	ctx.SetBody(marketplaceJSON)
}

// buildCursorMarketplaceJSON lists each skill as a directory inside the same repo.
// Cursor resolves "source" as a path, not a remote git URL.
func (h *SkillsServingHandler) buildCursorMarketplaceJSON(ctx *fasthttp.RequestCtx) ([]byte, error) {
	skills, err := h.listAllSkills(ctx)
	if err != nil {
		return nil, err
	}

	plugins := make([]map[string]any, 0, len(skills)+1)
	for _, skillSummary := range skills {
		plugins = append(plugins, map[string]any{
			"name":        pluginNamePrefix + skillSummary.Name,
			"source":      pluginNamePrefix + skillSummary.Name,
			"description": skillSummary.Description,
			"version":     skillSummary.LatestVersion,
		})
	}
	if len(skills) > 0 {
		allSkillsVersion, versionErr := h.store.GetAllSkillsVersion(ctx)
		if versionErr != nil {
			logger.Error("all-skills: failed to get version: %v", versionErr)
			SendError(ctx, fasthttp.StatusInternalServerError, "failed to get all-skills version")
			return nil, versionErr
		}
		plugins = append(plugins, map[string]any{
			"name":        allSkillsPluginName,
			"source":      allSkillsPluginName,
			"description": "All Gateway skills bundled in a single plugin.",
			"version":     allSkillsVersion,
		})
	}

	result := map[string]any{
		"name": "gateway-skills",
		"owner": map[string]any{
			"name": "Gateway",
		},
		"metadata": map[string]any{
			"description": "Gateway skills",
		},
		"plugins": plugins,
	}
	return json.MarshalIndent(result, "", "  ")
}

// ============================================================================
// Git repository abstraction
// ============================================================================

// GitRepoFile represents a single file to include in a generated git repository.
type GitRepoFile struct {
	Path    string // relative path within the repo (e.g. ".claude-plugin/plugin.json")
	Content []byte
}

// GitRepoSpec describes the full contents of a git repository to be built.
// All git serving paths (plugin install, marketplace clone) produce a
// GitRepoSpec and then feed it through the same buildGitRepo → serveGitRepo
// pipeline.
type GitRepoSpec struct {
	Files []GitRepoFile
	Label string // human-readable label for error logs (e.g. skill name)
}

// buildGitRepo creates an in-memory bare git repository from a GitRepoSpec.
func buildGitRepo(spec *GitRepoSpec) (*memory.Storage, error) {
	storage := memory.NewStorage()
	wt := memfs.New()
	repo, err := git.Init(storage, wt)
	if err != nil {
		return nil, fmt.Errorf("git init: %w", err)
	}

	headRef := plumbing.NewSymbolicReference(plumbing.HEAD, plumbing.NewBranchReferenceName("main"))
	err = storage.SetReference(headRef)
	if err != nil {
		return nil, fmt.Errorf("set HEAD: %w", err)
	}

	for _, f := range spec.Files {
		if err := writeBillyFile(wt, f.Path, f.Content); err != nil {
			return nil, fmt.Errorf("write %s: %w", f.Path, err)
		}
	}

	w, err := repo.Worktree()
	if err != nil {
		return nil, fmt.Errorf("get worktree: %w", err)
	}
	if _, err := w.Add("."); err != nil {
		return nil, fmt.Errorf("stage files: %w", err)
	}
	// Use a fixed epoch so the same skill data always produces the same commit
	// hash. Git clone does GET /info/refs then POST /git-upload-pack as two
	// independent requests — if the commit hash changes between them (e.g. from
	// time.Now()), the client's "want" hash won't exist in the second repo and
	// git upload-pack fails with "not our ref".
	_, err = w.Commit("serve "+spec.Label, &git.CommitOptions{
		Author: &object.Signature{
			Name:  "Gateway",
			Email: "gateway@getgateway.ai",
			When:  time.Unix(0, 0),
		},
	})
	if err != nil {
		return nil, fmt.Errorf("commit: %w", err)
	}
	return storage, nil
}

// ============================================================================
// Git repo spec assemblers
// ============================================================================

// assemblePluginRepoSpec builds a GitRepoSpec for a single skill plugin.
// Layout:
//
//	.<harness>-plugin/plugin.json
//	skills/<skill-name>/SKILL.md
//	skills/<skill-name>/<file-path>...
func (h *SkillsServingHandler) assemblePluginRepoSpec(ctx context.Context, skill *tables.TableSkill, harness string) (*GitRepoSpec, error) {
	var files []GitRepoFile
	var totalSize int64
	addRepoFile := func(repoFile GitRepoFile) error {
		totalSize += int64(len(repoFile.Content))
		if totalSize > maxSkillGitRepoSize {
			return fmt.Errorf("skill repo exceeds %d MB size limit", maxSkillGitRepoSize/(1024*1024))
		}
		files = append(files, repoFile)
		return nil
	}

	// Plugin manifest
	manifestDir := manifestDirName(harness)
	manifestJSON, err := json.MarshalIndent(buildPluginManifest(skill, harness), "", "  ")
	if err != nil {
		return nil, fmt.Errorf("marshal plugin.json: %w", err)
	}
	if err := addRepoFile(GitRepoFile{Path: path.Join(manifestDir, "plugin.json"), Content: manifestJSON}); err != nil {
		return nil, err
	}

	// SKILL.md
	if err := addRepoFile(GitRepoFile{
		Path:    path.Join("skills", skill.Name, "SKILL.md"),
		Content: []byte(composeSkillMD(skill)),
	}); err != nil {
		return nil, err
	}

	// Attached files
	for i := range skill.Files {
		file := &skill.Files[i]
		data, err := fetchFileContentForArchive(ctx, file, h.objectStore)
		if err != nil {
			logger.Error("skill %s: repo spec: failed to fetch file %s: %v", skill.Name, file.Path, err)
			continue
		}
		if err := addRepoFile(GitRepoFile{
			Path:    path.Join("skills", buildSkillFilePath(skill.Name, file)),
			Content: data,
		}); err != nil {
			return nil, err
		}
	}

	return &GitRepoSpec{Files: files, Label: skill.Name + " " + skill.LatestVersion}, nil
}

// assembleAllSkillsRepoSpec builds a GitRepoSpec bundling every skill into one plugin.
// Layout:
//
//	.<harness>-plugin/plugin.json
//	skills/<skill-name>/SKILL.md   (for each skill)
//	skills/<skill-name>/<files>... (for each skill)
func (h *SkillsServingHandler) assembleAllSkillsRepoSpec(ctx context.Context, harness string) (*GitRepoSpec, error) {
	skills, _, err := h.store.ListSkills(ctx, configstore.SkillListQueryParams{Limit: 10000, SortBy: "name", Order: "asc"})
	if err != nil {
		return nil, fmt.Errorf("list skills: %w", err)
	}
	version, err := h.store.GetAllSkillsVersion(ctx)
	if err != nil {
		return nil, fmt.Errorf("get all-skills version: %w", err)
	}

	var repoFiles []GitRepoFile
	var totalSize int64
	addRepoFile := func(repoFile GitRepoFile) error {
		totalSize += int64(len(repoFile.Content))
		if totalSize > maxSkillGitRepoSize {
			return fmt.Errorf("all-skills repo exceeds %d MB size limit", maxSkillGitRepoSize/(1024*1024))
		}
		repoFiles = append(repoFiles, repoFile)
		return nil
	}

	// Plugin manifest — reuse buildPluginManifest with a synthetic skill record
	allSkillsSkill := &tables.TableSkill{
		Name:          strings.TrimPrefix(allSkillsPluginName, pluginNamePrefix),
		Description:   "All Gateway skills bundled in a single plugin.",
		LatestVersion: version,
	}
	manifestDir := manifestDirName(harness)
	manifestJSON, _ := json.MarshalIndent(buildPluginManifest(allSkillsSkill, harness), "", "  ")
	if err := addRepoFile(GitRepoFile{Path: path.Join(manifestDir, "plugin.json"), Content: manifestJSON}); err != nil {
		return nil, err
	}

	// Each skill's SKILL.md + files
	for i := range skills {
		// Fetch full skill with blob data
		full, err := h.store.GetSkillByName(ctx, skills[i].Name)
		if err != nil {
			logger.Error("all-skills: failed to get skill %s: %v", skills[i].Name, err)
			continue
		}
		if err := addRepoFile(GitRepoFile{
			Path:    path.Join("skills", full.Name, "SKILL.md"),
			Content: []byte(composeSkillMD(full)),
		}); err != nil {
			return nil, err
		}
		for j := range full.Files {
			file := &full.Files[j]
			data, err := fetchFileContentForArchive(ctx, file, h.objectStore)
			if err != nil {
				logger.Error("all-skills: failed to fetch file %s/%s: %v", full.Name, file.Path, err)
				continue
			}
			if err := addRepoFile(GitRepoFile{
				Path:    path.Join("skills", buildSkillFilePath(full.Name, file)),
				Content: data,
			}); err != nil {
				return nil, err
			}
		}
	}

	return &GitRepoSpec{Files: repoFiles, Label: "all-skills"}, nil
}

// assembleCursorMarketplaceRepoSpec builds one git repo Cursor can clone.
// Layout:
//
//	.cursor-plugin/marketplace.json
//	gateway-<skill>/.cursor-plugin/plugin.json
//	gateway-<skill>/skills/<skill>/SKILL.md
//	gateway-all-skills/...
func (h *SkillsServingHandler) assembleCursorMarketplaceRepoSpec(ctx *fasthttp.RequestCtx) (*GitRepoSpec, error) {
	skills, err := h.listAllSkills(ctx)
	if err != nil {
		return nil, err
	}

	var repoFiles []GitRepoFile
	var totalSize int64
	addRepoFile := func(repoFile GitRepoFile) error {
		totalSize += int64(len(repoFile.Content))
		if totalSize > maxSkillGitRepoSize {
			return fmt.Errorf("cursor marketplace exceeds %d MB size limit", maxSkillGitRepoSize/(1024*1024))
		}
		repoFiles = append(repoFiles, repoFile)
		return nil
	}

	for i := range skills {
		full, getErr := h.store.GetSkillByName(ctx, skills[i].Name)
		if getErr != nil {
			logger.Error("cursor marketplace: failed to get skill %s: %v", skills[i].Name, getErr)
			continue
		}
		spec, specErr := h.assemblePluginRepoSpec(ctx, full, "cursor")
		if specErr != nil {
			return nil, specErr
		}
		prefix := pluginNamePrefix + full.Name
		for _, repoFile := range spec.Files {
			if err := addRepoFile(GitRepoFile{
				Path:    path.Join(prefix, repoFile.Path),
				Content: repoFile.Content,
			}); err != nil {
				return nil, err
			}
		}
	}

	if len(skills) > 0 {
		allSpec, allErr := h.assembleAllSkillsRepoSpec(ctx, "cursor")
		if allErr != nil {
			return nil, allErr
		}
		for _, repoFile := range allSpec.Files {
			if err := addRepoFile(GitRepoFile{
				Path:    path.Join(allSkillsPluginName, repoFile.Path),
				Content: repoFile.Content,
			}); err != nil {
				return nil, err
			}
		}
	}

	marketplaceJSON, err := h.buildCursorMarketplaceJSON(ctx)
	if err != nil {
		return nil, err
	}
	if err := addRepoFile(GitRepoFile{
		Path:    ".cursor-plugin/marketplace.json",
		Content: marketplaceJSON,
	}); err != nil {
		return nil, err
	}

	return &GitRepoSpec{Files: repoFiles, Label: "cursor-marketplace"}, nil
}

// assembleMarketplaceRepoSpec builds a GitRepoSpec for a marketplace git repo.
// Claude Code: .claude-plugin/marketplace.json
// Codex:       .agents/plugins/marketplace.json
// Cursor:      .cursor-plugin/marketplace.json (plugins are embedded separately)
func assembleMarketplaceRepoSpec(marketplaceJSON []byte, harness string) *GitRepoSpec {
	var manifestPath string
	switch harness {
	case "codex":
		manifestPath = ".agents/plugins/marketplace.json"
	default:
		manifestPath = path.Join(manifestDirName(harness), "marketplace.json")
	}
	return &GitRepoSpec{
		Files: []GitRepoFile{
			{Path: manifestPath, Content: marketplaceJSON},
		},
		Label: harness + "-marketplace",
	}
}

// ============================================================================
// Git smart HTTP serving via direct git upload-pack
// ============================================================================

// registerGitRoutes registers Git smart HTTP routes for a given harness.
func (h *SkillsServingHandler) registerGitRoutes(r *router.Router, harness string) {
	base := "/api/skills/serve/" + harness + "/plugins/{skill-name}"
	r.GET(base+"/info/refs", h.servePluginGit(harness))
	r.POST(base+"/git-upload-pack", h.servePluginGit(harness))
}

// servePluginGit handles git smart HTTP for per-plugin repos.
// Plugin names in the URL are prefixed with "gateway-". The special name
// "gateway-all-skills" serves a bundled repo containing every skill.
func (h *SkillsServingHandler) servePluginGit(harness string) fasthttp.RequestHandler {
	return func(ctx *fasthttp.RequestCtx) {
		rawName := ""
		if val := ctx.UserValue("skill-name"); val != nil {
			rawName, _ = val.(string)
		}
		if rawName == "" {
			SendError(ctx, fasthttp.StatusBadRequest, "skill name is required")
			return
		}

		repoBase := "/api/skills/serve/" + harness + "/plugins/" + rawName

		// Handle the bundled "all skills" plugin.
		if rawName == allSkillsPluginName {
			spec, err := h.assembleAllSkillsRepoSpec(ctx, harness)
			if err != nil {
				logger.Error("all-skills: failed to assemble repo spec: %v", err)
				SendError(ctx, fasthttp.StatusInternalServerError, "failed to prepare all-skills plugin")
				return
			}
			serveGitRepo(ctx, spec, repoBase)
			return
		}

		// Strip the "gateway-" prefix to look up the actual skill name.
		skillName := strings.TrimPrefix(rawName, pluginNamePrefix)
		skill, err := h.store.GetSkillByName(ctx, skillName)
		if err != nil {
			if errors.Is(err, configstore.ErrNotFound) {
				SendError(ctx, fasthttp.StatusNotFound, fmt.Sprintf("skill %q not found", skillName))
				return
			}
			logger.Error("failed to get skill %s: %v", skillName, err)
			SendError(ctx, fasthttp.StatusInternalServerError, "failed to retrieve skill")
			return
		}

		spec, err := h.assemblePluginRepoSpec(ctx, skill, harness)
		if err != nil {
			logger.Error("skill %s: failed to assemble repo spec: %v", skill.Name, err)
			SendError(ctx, fasthttp.StatusInternalServerError, "failed to prepare plugin git repository")
			return
		}

		serveGitRepo(ctx, spec, repoBase)
	}
}

// codexMarketplaceGit returns a handler that serves the Codex marketplace as a
// git repo. Codex clones the marketplace URL itself (unlike Claude Code which
// fetches marketplace.json as plain HTTP).
func (h *SkillsServingHandler) codexMarketplaceGit() fasthttp.RequestHandler {
	repoBase := "/api/skills/serve/codex"
	return func(ctx *fasthttp.RequestCtx) {
		marketplaceJSON, err := h.buildCodexMarketplaceJSON(ctx)
		if err != nil {
			return // error already sent
		}

		spec := assembleMarketplaceRepoSpec(marketplaceJSON, "codex")
		serveGitRepo(ctx, spec, repoBase)
	}
}

// cursorMarketplaceGit serves the Cursor marketplace as one git repo.
// The clone contains marketplace.json plus one directory per plugin.
func (h *SkillsServingHandler) cursorMarketplaceGit() fasthttp.RequestHandler {
	repoBase := "/api/skills/serve/cursor"
	return func(ctx *fasthttp.RequestCtx) {
		spec, err := h.assembleCursorMarketplaceRepoSpec(ctx)
		if err != nil {
			logger.Error("cursor marketplace: failed to assemble repo spec: %v", err)
			if ctx.Response.StatusCode() == 0 || ctx.Response.StatusCode() == fasthttp.StatusOK {
				SendError(ctx, fasthttp.StatusInternalServerError, "failed to prepare cursor marketplace")
			}
			return
		}
		serveGitRepo(ctx, spec, repoBase)
	}
}

// serveGitRepo builds a git repo from a spec and serves it over git smart HTTP
// without calling the system git binary.
func serveGitRepo(ctx *fasthttp.RequestCtx, spec *GitRepoSpec, repoBase string) {
	storage, err := buildGitRepo(spec)
	if err != nil {
		logger.Error("%s: failed to build git repo: %v", spec.Label, err)
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to build git repository")
		return
	}

	pathInfo := strings.TrimPrefix(string(ctx.Path()), repoBase)
	protocolV2 := strings.Contains(string(ctx.Request.Header.Peek("Git-Protocol")), "version=2")
	if strings.HasSuffix(pathInfo, "/info/refs") {
		serveInfoRefs(ctx, storage, protocolV2)
	} else if strings.HasSuffix(pathInfo, "/git-upload-pack") {
		if err := serveUploadPack(ctx, storage, protocolV2); err != nil {
			logger.Error("%s: git upload-pack failed: %v", spec.Label, err)
			SendError(ctx, fasthttp.StatusInternalServerError, "git upload-pack failed")
		}
	} else {
		SendError(ctx, fasthttp.StatusNotFound, "unknown git endpoint")
	}
}

// serveInfoRefs handles GET /info/refs?service=git-upload-pack.
func serveInfoRefs(ctx *fasthttp.RequestCtx, storage *memory.Storage, protocolV2 bool) {
	serviceName := string(ctx.QueryArgs().Peek("service"))
	if serviceName == "" {
		serviceName = "git-upload-pack"
	}
	if serviceName != "git-upload-pack" {
		SendError(ctx, fasthttp.StatusForbidden, "service not available")
		return
	}

	head, err := repoHeadHash(storage)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "git info/refs failed")
		return
	}

	ctx.Response.Header.Set("Cache-Control", "no-cache")
	ctx.SetContentType(fmt.Sprintf("application/x-%s-advertisement", serviceName))
	ctx.SetStatusCode(fasthttp.StatusOK)
	ctx.Write(pktLine("# service=" + serviceName + "\n")) //nolint:errcheck
	ctx.Write(pktFlush())                                 //nolint:errcheck
	if protocolV2 {
		ctx.Write(advertiseRefsV2()) //nolint:errcheck
		return
	}
	ctx.Write(advertiseRefsV1(head)) //nolint:errcheck
}

// serveUploadPack handles POST /git-upload-pack.
func serveUploadPack(ctx *fasthttp.RequestCtx, storage *memory.Storage, protocolV2 bool) error {
	body, err := uploadPackResponse(storage, ctx.PostBody(), protocolV2)
	if err != nil {
		return err
	}
	ctx.Response.Header.Set("Cache-Control", "no-cache")
	ctx.SetContentType("application/x-git-upload-pack-result")
	ctx.SetStatusCode(fasthttp.StatusOK)
	ctx.SetBody(body)
	return nil
}

// pktLine encodes a string as a git pkt-line (4-hex-digit length prefix + data).
func pktLine(s string) []byte {
	return []byte(fmt.Sprintf("%04x%s", len(s)+4, s))
}

// pktFlush returns the git pkt-line flush packet.
func pktFlush() []byte {
	return []byte("0000")
}

// writeBillyFile writes data to a file in a billy in-memory filesystem,
// creating parent directories as needed.
func writeBillyFile(fs billy.Filesystem, filePath string, data []byte) error {
	dir := path.Dir(filePath)
	if dir != "." && dir != "/" {
		if err := fs.MkdirAll(dir, 0755); err != nil {
			return fmt.Errorf("mkdir %s: %w", dir, err)
		}
	}
	f, err := fs.Create(filePath)
	if err != nil {
		return fmt.Errorf("create %s: %w", filePath, err)
	}
	defer f.Close()
	_, err = f.Write(data)
	if err != nil {
		return fmt.Errorf("write %s: %w", filePath, err)
	}
	return nil
}

// ============================================================================
// Plugin manifest generation
// ============================================================================

// manifestDirName returns the plugin manifest directory name for a harness.
// Claude Code uses ".claude-plugin", Codex uses ".codex-plugin",
// Cursor uses ".cursor-plugin". Antigravity expects plugin.json at the repo root.
func manifestDirName(harness string) string {
	switch harness {
	case "claude-code":
		return ".claude-plugin"
	case "codex":
		return ".codex-plugin"
	case "cursor":
		return ".cursor-plugin"
	case "antigravity":
		return "."
	default:
		return "." + harness + "-plugin"
	}
}

// buildPluginManifest creates the plugin.json for a given harness.
func buildPluginManifest(skill *tables.TableSkill, harness string) map[string]any {
	manifest := map[string]any{
		"name":        pluginNamePrefix + skill.Name,
		"description": skill.Description,
		"version":     skill.LatestVersion,
	}
	switch harness {
	case "codex":
		// Format name for display: replace hyphens with spaces, title case
		displayName := strings.ReplaceAll(skill.Name, "-", " ")
		displayName = cases.Title(language.English).String(displayName)
		manifest["interface"] = map[string]any{
			"displayName":      displayName,
			"shortDescription": skill.Description,
			"category":         "Productivity",
		}
	case "antigravity":
		// Antigravity plugin.json allows only name and description.
		return map[string]any{
			"name":        pluginNamePrefix + skill.Name,
			"description": skill.Description,
		}
	}
	return manifest
}

// ============================================================================
// SKILL.md composition
// ============================================================================

// composeSkillMD builds the full SKILL.md from DB fields:
// YAML frontmatter (standard fields → extra_frontmatter → metadata) + body.
func composeSkillMD(skill *tables.TableSkill) string {
	var b strings.Builder
	b.WriteString("---\n")

	// Standard fields first
	b.WriteString("name: ")
	b.WriteString(yamlScalar(skill.Name))
	b.WriteString("\n")

	b.WriteString("description: ")
	b.WriteString(yamlScalar(skill.Description))
	b.WriteString("\n")

	if skill.License != nil && *skill.License != "" {
		b.WriteString("license: ")
		b.WriteString(yamlScalar(*skill.License))
		b.WriteString("\n")
	}
	if skill.Compatibility != nil && *skill.Compatibility != "" {
		b.WriteString("compatibility: ")
		b.WriteString(yamlScalar(*skill.Compatibility))
		b.WriteString("\n")
	}
	if skill.AllowedTools != nil && *skill.AllowedTools != "" {
		b.WriteString("allowed-tools: ")
		b.WriteString(yamlScalar(*skill.AllowedTools))
		b.WriteString("\n")
	}

	// Extra frontmatter fields spread as top-level YAML keys
	// Sort keys for deterministic output
	if len(skill.ExtraFrontmatter) > 0 {
		extraKeys := make([]string, 0, len(skill.ExtraFrontmatter))
		for k := range skill.ExtraFrontmatter {
			if !configstore.IsSkillReservedFrontmatterField(k) {
				extraKeys = append(extraKeys, k)
			}
		}
		sort.Strings(extraKeys)
		for _, k := range extraKeys {
			writeYAMLKeyValue(&b, k, skill.ExtraFrontmatter[k], 0)
		}
	}

	// Metadata as nested block
	if len(skill.Metadata) > 0 {
		b.WriteString("metadata:\n")
		metaKeys := make([]string, 0, len(skill.Metadata))
		for k := range skill.Metadata {
			metaKeys = append(metaKeys, k)
		}
		sort.Strings(metaKeys)
		for _, k := range metaKeys {
			b.WriteString("  ")
			b.WriteString(k)
			b.WriteString(": ")
			b.WriteString(yamlMetadataScalar(skill.Metadata[k]))
			b.WriteString("\n")
		}
	}

	b.WriteString("---\n")
	b.WriteString(skill.SkillMDBody)

	return b.String()
}

// yamlScalar returns a YAML-safe representation of a string value.
// Always quotes the value to prevent YAML parsers from reinterpreting
// strings that look like booleans, numbers, dates, or other scalars.
func yamlScalar(s string) string {
	if s == "" {
		return `""`
	}
	escaped := strings.ReplaceAll(s, `\`, `\\`)
	escaped = strings.ReplaceAll(escaped, `"`, `\"`)
	escaped = strings.ReplaceAll(escaped, "\n", `\n`)
	escaped = strings.ReplaceAll(escaped, "\r", `\r`)
	return `"` + escaped + `"`
}

func yamlMetadataScalar(s string) string {
	return s
}

// writeYAMLKeyValue writes a key-value pair to a YAML builder.
// Handles nested maps and slices with indentation.
func writeYAMLKeyValue(b *strings.Builder, key string, value any, indent int) {
	prefix := strings.Repeat("  ", indent)
	switch v := value.(type) {
	case map[string]any:
		b.WriteString(prefix)
		b.WriteString(key)
		b.WriteString(":\n")
		writeYAMLMapEntries(b, v, indent+1)
	case []any:
		b.WriteString(prefix)
		b.WriteString(key)
		b.WriteString(":\n")
		writeYAMLListItems(b, v, indent+1)
	default:
		b.WriteString(prefix)
		b.WriteString(key)
		b.WriteString(": ")
		switch val := value.(type) {
		case bool:
			if val {
				b.WriteString("true")
			} else {
				b.WriteString("false")
			}
		case float64:
			// JSON numbers unmarshal as float64
			if val == float64(int64(val)) {
				fmt.Fprintf(b, "%d", int64(val))
			} else {
				fmt.Fprintf(b, "%g", val)
			}
		case string:
			b.WriteString(yamlScalar(val))
		default:
			b.WriteString(yamlScalar(fmt.Sprintf("%v", value)))
		}
		b.WriteString("\n")
	}
}

func writeYAMLMapEntries(b *strings.Builder, values map[string]any, indent int) {
	keys := make([]string, 0, len(values))
	for k := range values {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		writeYAMLKeyValue(b, k, values[k], indent)
	}
}

func writeYAMLListItems(b *strings.Builder, values []any, indent int) {
	prefix := strings.Repeat("  ", indent)
	for _, item := range values {
		switch elem := item.(type) {
		case map[string]any:
			b.WriteString(prefix)
			b.WriteString("-\n")
			writeYAMLMapEntries(b, elem, indent+1)
		case []any:
			b.WriteString(prefix)
			b.WriteString("-\n")
			writeYAMLListItems(b, elem, indent+1)
		default:
			b.WriteString(prefix)
			b.WriteString("- ")
			writeYAMLInlineValue(b, elem)
			b.WriteString("\n")
		}
	}
}

// writeYAMLInlineValue writes a scalar value inline (no key prefix, no newline).
// Used for scalar values inside arrays.
func writeYAMLInlineValue(b *strings.Builder, value any) {
	switch v := value.(type) {
	case bool:
		if v {
			b.WriteString("true")
		} else {
			b.WriteString("false")
		}
	case float64:
		if v == float64(int64(v)) {
			fmt.Fprintf(b, "%d", int64(v))
		} else {
			fmt.Fprintf(b, "%g", v)
		}
	case string:
		b.WriteString(yamlScalar(v))
	default:
		b.WriteString(yamlScalar(fmt.Sprintf("%v", value)))
	}
}

// ============================================================================
// Individual file serving
// ============================================================================

// genericFileDownload serves GET /api/skills/serve/{skill-name}/files/{filepath:*}
func (h *SkillsServingHandler) genericFileDownload(ctx *fasthttp.RequestCtx) {
	h.doServeFileContent(ctx)
}

func (h *SkillsServingHandler) doServeFileContent(ctx *fasthttp.RequestCtx) {
	skill, ok := h.lookupSkillByPathParam(ctx)
	if !ok {
		return
	}

	filePath, ok := decodeStringPathParam(ctx, "filepath", "file path")
	if !ok {
		return
	}

	// Find matching file
	var matchedFile *tables.TableSkillFile
	for i := range skill.Files {
		f := &skill.Files[i]
		if f.NormalizedPath() == filePath {
			matchedFile = f
			break
		}
	}

	if matchedFile == nil {
		SendError(ctx, fasthttp.StatusNotFound, "file not found")
		return
	}

	serveSkillFile(ctx, matchedFile, h.objectStore, skill.Name)
}

// serveSkillFile streams file content based on source type.
func serveSkillFile(ctx *fasthttp.RequestCtx, file *tables.TableSkillFile, objStore objectstore.ObjectStore, skillName string) {
	if file.MimeType != "" {
		ctx.SetContentType(file.MimeType)
	} else {
		ctx.SetContentType("application/octet-stream")
	}
	ctx.Response.Header.Set("Content-Disposition", fmt.Sprintf(`attachment; filename="%s"`, path.Base(file.Path)))

	switch file.SourceType {
	case tables.SkillSourceTypeURL:
		if file.SourceURL == nil || *file.SourceURL == "" {
			logger.Error("skill %s file %s: url source has no source_url", skillName, file.Path)
			SendError(ctx, fasthttp.StatusInternalServerError, "file source URL not configured")
			return
		}
		data, err := fetchURLSafe(ctx, *file.SourceURL)
		if err != nil {
			logger.Error("skill %s file %s: failed to fetch from URL %s: %v", skillName, file.Path, redactURLForLog(*file.SourceURL), err)
			SendError(ctx, fasthttp.StatusBadGateway, "failed to fetch file from source URL")
			return
		}
		ctx.SetStatusCode(fasthttp.StatusOK)
		ctx.SetBody(data)

	case tables.SkillSourceTypeText, tables.SkillSourceTypeDataURL, tables.SkillSourceTypeUpload:
		data, err := fetchStoredFileContent(ctx, file, objStore)
		if err != nil {
			logger.Error("skill %s file %s: failed to retrieve stored content: %v", skillName, file.Path, err)
			SendError(ctx, fasthttp.StatusInternalServerError, "failed to retrieve file content")
			return
		}
		ctx.SetStatusCode(fasthttp.StatusOK)
		ctx.SetBody(data)

	default:
		SendError(ctx, fasthttp.StatusInternalServerError, "unsupported file source type")
	}
}

func redactURLForLog(rawURL string) string {
	u, err := url.Parse(rawURL)
	if err != nil {
		return "<invalid-url>"
	}
	u.User = nil
	u.RawQuery = ""
	u.Fragment = ""
	return u.String()
}

// fetchStoredFileContent retrieves file bytes from object storage or DB blob.
func fetchStoredFileContent(ctx context.Context, file *tables.TableSkillFile, objStore objectstore.ObjectStore) ([]byte, error) {
	// Try object storage first; fall back to DB blob if object store
	// fails (e.g. files created before object store was configured still
	// have their data in the blob table).
	if objStore != nil && file.StorageKey != nil && *file.StorageKey != "" {
		data, err := objStore.Get(ctx, *file.StorageKey)
		if err == nil {
			return data, nil
		}
		logger.Warn("object store get failed for key %s, falling back to blob: %v", *file.StorageKey, err)
	}
	// Fall back to DB blob
	if file.Blob != nil {
		return file.Blob.Data, nil
	}
	if file.BlobID != nil && *file.BlobID != "" {
		return nil, fmt.Errorf("blob_id set but blob data not preloaded (blob_id=%s)", *file.BlobID)
	}
	return nil, fmt.Errorf("no storage_key or blob_id available for file %s", file.Path)
}

// fetchFileContentForArchive retrieves file bytes for archive generation.
// Same logic as serveSkillFile but returns bytes instead of writing to response.
func fetchFileContentForArchive(ctx context.Context, file *tables.TableSkillFile, objStore objectstore.ObjectStore) ([]byte, error) {
	switch file.SourceType {
	case tables.SkillSourceTypeURL:
		if file.SourceURL == nil || *file.SourceURL == "" {
			return nil, fmt.Errorf("url source has no source_url")
		}
		return fetchURLSafe(ctx, *file.SourceURL)

	case tables.SkillSourceTypeText, tables.SkillSourceTypeDataURL, tables.SkillSourceTypeUpload:
		// Handle transient pre-storage content (available at create/update time
		// before files are persisted to blob/object storage).
		if file.InlineContent != nil && *file.InlineContent != "" {
			return []byte(*file.InlineContent), nil
		}
		if file.DataURL != nil && *file.DataURL != "" {
			parts := strings.SplitN(*file.DataURL, ",", 2)
			if len(parts) == 2 {
				if strings.Contains(parts[0], ";base64") {
					data, err := base64.StdEncoding.DecodeString(parts[1])
					if err == nil {
						return data, nil
					}
				} else {
					// Plain data URL payloads are percent-encoded; '+' remains literal here.
					data, err := url.PathUnescape(parts[1])
					if err != nil {
						return nil, fmt.Errorf("dataurl percent decode failed: %w", err)
					}
					return []byte(data), nil
				}
			}
		}
		return fetchStoredFileContent(ctx, file, objStore)

	default:
		return nil, fmt.Errorf("unsupported source type %s", file.SourceType)
	}
}

// ============================================================================
// Generic zip download
// ============================================================================

// allSkillsZipDownload serves GET /api/skills/serve/all/download.zip
// Returns a zip archive containing all skills.
func (h *SkillsServingHandler) allSkillsZipDownload(ctx *fasthttp.RequestCtx) {
	skills, err := h.listAllSkills(ctx)
	if err != nil {
		logger.Error("all-skills zip: failed to list skills: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to list skills")
		return
	}

	ctx.SetContentType("application/zip")
	ctx.Response.Header.Set("Content-Disposition", `attachment; filename="all-skills.zip"`)
	ctx.SetStatusCode(fasthttp.StatusOK)

	streamCtx, cancelStream := context.WithCancel(context.Background())
	requestDone := ctx.Done()
	go func() {
		select {
		case <-requestDone:
			cancelStream()
		case <-streamCtx.Done():
		}
	}()

	// Stream the zip directly to the response -- no full in-memory buffer.
	ctx.Response.SetBodyStreamWriter(func(w *bufio.Writer) {
		defer cancelStream()
		zw := zip.NewWriter(w)

		for _, s := range skills {
			full, err := h.store.GetSkillByName(streamCtx, s.Name)
			if err != nil {
				logger.Error("all-skills zip: failed to get skill %s: %v", s.Name, err)
				continue
			}
			composed := composeSkillMD(full)
			if err := writeZipEntry(zw, path.Join(full.Name, "SKILL.md"), []byte(composed)); err != nil {
				logger.Error("all-skills zip: failed to write skill %s manifest: %v", full.Name, err)
				return
			}

			for i := range full.Files {
				file := &full.Files[i]
				data, err := fetchFileContentForArchive(streamCtx, file, h.objectStore)
				if err != nil {
					continue
				}
				filePath := buildSkillFilePath(full.Name, file)
				if err := writeZipEntry(zw, filePath, data); err != nil {
					logger.Error("all-skills zip: failed to write file %s/%s: %v", full.Name, file.Path, err)
					return
				}
			}
			// Flush after each skill so data trickles to the client
			// instead of buffering the entire archive.
			if err := w.Flush(); err != nil {
				logger.Error("all-skills zip: failed to flush response: %v", err)
				return
			}
		}

		if err := zw.Close(); err != nil {
			logger.Error("all-skills zip: failed to close zip: %v", err)
			return
		}
		if err := w.Flush(); err != nil {
			logger.Error("all-skills zip: failed to flush response: %v", err)
		}
	})
}

// genericZipDownload serves GET /api/skills/serve/{skill-name}/download.zip
// Returns a raw Agent Skills directory zip without the plugin wrapper.
// Supports optional ?version=X.Y.Z query parameter to download a specific version snapshot.
func (h *SkillsServingHandler) genericZipDownload(ctx *fasthttp.RequestCtx) {
	skill, ok := h.lookupSkillByPathParam(ctx)
	if !ok {
		return
	}

	if versionParam := strings.TrimSpace(string(ctx.QueryArgs().Peek("version"))); versionParam != "" {
		found, err := h.store.GetSkillVersion(ctx, skill.ID, versionParam)
		if err != nil {
			if errors.Is(err, configstore.ErrNotFound) {
				SendError(ctx, fasthttp.StatusNotFound, fmt.Sprintf("version %q not found", versionParam))
				return
			}
			logger.Error("failed to get skill version for zip download: %v", err)
			SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
			return
		}
		// Copy skill to avoid mutating cached/shared pointer and overlay version snapshot.
		versioned := *skill
		versioned.SkillMDBody = found.SkillMDBody
		versioned.LatestVersion = found.Version
		fields := configstore.ExtractSkillFieldsFromFrontmatter(found.FrontmatterSnapshot)
		versioned.Description = fields.Description
		versioned.License = fields.License
		versioned.Compatibility = fields.Compatibility
		versioned.AllowedTools = fields.AllowedTools
		versioned.Metadata = fields.Metadata
		versioned.ExtraFrontmatter = fields.ExtraFrontmatter
		versioned.Files = found.Files
		skill = &versioned
	}

	ctx.SetContentType("application/zip")
	ctx.Response.Header.Set("Content-Disposition", fmt.Sprintf(`attachment; filename="%s.zip"`, skill.Name))
	ctx.SetStatusCode(fasthttp.StatusOK)

	streamCtx, cancelStream := context.WithCancel(context.Background())
	requestDone := ctx.Done()
	go func() {
		select {
		case <-requestDone:
			cancelStream()
		case <-streamCtx.Done():
		}
	}()

	// Stream the zip directly to the response -- no full in-memory buffer.
	ctx.Response.SetBodyStreamWriter(func(w *bufio.Writer) {
		defer cancelStream()
		zw := zip.NewWriter(w)

		// Write SKILL.md
		composed := composeSkillMD(skill)
		if err := writeZipEntry(zw, path.Join(skill.Name, "SKILL.md"), []byte(composed)); err != nil {
			logger.Error("skill %s: zip: failed to write manifest: %v", skill.Name, err)
			return
		}

		// Write files
		for i := range skill.Files {
			file := &skill.Files[i]
			data, err := fetchFileContentForArchive(streamCtx, file, h.objectStore)
			if err != nil {
				logger.Error("skill %s: zip: failed to fetch file %s: %v", skill.Name, file.Path, err)
				continue
			}

			filePath := buildSkillFilePath(skill.Name, file)
			if err := writeZipEntry(zw, filePath, data); err != nil {
				logger.Error("skill %s: zip: failed to write file %s: %v", skill.Name, file.Path, err)
				return
			}
			// Flush after each file so data trickles to the client.
			if err := w.Flush(); err != nil {
				logger.Error("skill %s: zip: failed to flush response: %v", skill.Name, err)
				return
			}
		}

		if err := zw.Close(); err != nil {
			logger.Error("skill %s: failed to close zip: %v", skill.Name, err)
			return
		}
		if err := w.Flush(); err != nil {
			logger.Error("skill %s: zip: failed to flush response: %v", skill.Name, err)
		}
	})
}

// ============================================================================
// Helpers
// ============================================================================

func writeZipEntry(zw *zip.Writer, name string, data []byte) error {
	fw, err := zw.Create(name)
	if err != nil {
		return err
	}
	if _, err := fw.Write(data); err != nil {
		return err
	}
	return nil
}

// buildSkillFilePath computes the relative file path within the skill directory.
// e.g., <skill-name>/nested/path/file.py
func buildSkillFilePath(skillName string, file *tables.TableSkillFile) string {
	return path.Join(skillName, file.Path)
}

// lookupSkillByPathParam extracts the skill-name path parameter and fetches the skill.
func (h *SkillsServingHandler) lookupSkillByPathParam(ctx *fasthttp.RequestCtx) (*tables.TableSkill, bool) {
	name, ok := decodeStringPathParam(ctx, "skill-name", "skill name")
	if !ok {
		return nil, false
	}

	skill, err := h.store.GetSkillByName(ctx, name)
	if err != nil {
		if errors.Is(err, configstore.ErrNotFound) {
			SendError(ctx, fasthttp.StatusNotFound, fmt.Sprintf("skill %q not found", name))
			return nil, false
		}
		logger.Error("failed to get skill %s: %v", name, err)
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to retrieve skill")
		return nil, false
	}
	return skill, true
}

func decodeStringPathParam(ctx *fasthttp.RequestCtx, paramName, displayName string) (string, bool) {
	val := ctx.UserValue(paramName)
	if val == nil {
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("%s is required", displayName))
		return "", false
	}
	raw, ok := val.(string)
	if !ok || raw == "" {
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("invalid %s", displayName))
		return "", false
	}
	decoded, err := url.PathUnescape(raw)
	if err != nil || decoded == "" {
		SendError(ctx, fasthttp.StatusBadRequest, fmt.Sprintf("invalid %s", displayName))
		return "", false
	}
	return decoded, true
}

// listAllSkills fetches all skills for marketplace generation.
func (h *SkillsServingHandler) listAllSkills(ctx *fasthttp.RequestCtx) ([]tables.TableSkill, error) {
	// Use a large limit to get all skills for the marketplace catalog
	skills, _, err := h.store.ListSkills(ctx, configstore.SkillListQueryParams{Limit: 10000, SortBy: "name", Order: "asc"})
	if err != nil {
		logger.Error("failed to list skills for marketplace: %v", err)
		SendError(ctx, fasthttp.StatusInternalServerError, "failed to list skills")
		return nil, err
	}
	return skills, nil
}

// resolveBaseURL derives the base URL from the request's Host header and scheme.
func (h *SkillsServingHandler) resolveBaseURL(ctx *fasthttp.RequestCtx) string {
	scheme := string(ctx.Request.Header.Peek("X-Forwarded-Proto"))
	if scheme == "" {
		if ctx.IsTLS() {
			scheme = "https"
		} else {
			scheme = "http"
		}
	}

	host := string(ctx.Request.Header.Peek("X-Forwarded-Host"))
	if host == "" {
		host = string(ctx.Host())
	}

	return scheme + "://" + host
}
