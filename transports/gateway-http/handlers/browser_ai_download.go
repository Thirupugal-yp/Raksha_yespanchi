package handlers

import (
	"archive/zip"
	"bufio"
	"bytes"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"time"

	"github.com/gateway/gateway/framework/logstore"
	"github.com/valyala/fasthttp"
)

func browserAISetupCandidates() map[string][]string {
	return map[string][]string{
		"YP_Raksha_Decoupled_Suite.zip": {
			filepath.Join("apps", "browser-guard", "release", "YP_Raksha_Decoupled_Suite.zip"),
			filepath.Join("release", "YP_Raksha_Decoupled_Suite.zip"),
			"/app/release/YP_Raksha_Decoupled_Suite.zip",
		},
		"Gateway_Guard_Setup.exe": {
			filepath.Join("apps", "browser-guard", "release", "YP_Raksha_Setup.exe"),
			filepath.Join("apps", "browser-guard", "release", "windows", "YP_Raksha_Setup.exe"),
			filepath.Join("apps", "browser-guard", "release", "Gateway_Guard_Setup.exe"),
			filepath.Join("apps", "browser-guard", "release", "windows", "Gateway_Guard_Setup.exe"),
			filepath.Join("release", "YP_Raksha_Setup.exe"),
			filepath.Join("release", "windows", "YP_Raksha_Setup.exe"),
			filepath.Join("release", "Gateway_Guard_Setup.exe"),
			"/app/release/YP_Raksha_Setup.exe",
			"/app/release/windows/YP_Raksha_Setup.exe",
			"/app/release/Gateway_Guard_Setup.exe",
		},
		"YP_Raksha_Setup.exe": {
			filepath.Join("apps", "browser-guard", "release", "YP_Raksha_Setup.exe"),
			filepath.Join("apps", "browser-guard", "release", "windows", "YP_Raksha_Setup.exe"),
			filepath.Join("apps", "browser-guard", "release", "Gateway_Guard_Setup.exe"),
			filepath.Join("release", "YP_Raksha_Setup.exe"),
			filepath.Join("release", "windows", "YP_Raksha_Setup.exe"),
			filepath.Join("release", "Gateway_Guard_Setup.exe"),
		},
		// Portable EXE (latest PyInstaller build) — preferred when newer than Setup.exe.
		"Gateway_Guard.exe": {
			filepath.Join("apps", "browser-guard", "release", "YP_Raksha.exe"),
			filepath.Join("apps", "browser-guard", "release", "windows", "YP_Raksha.exe"),
			filepath.Join("apps", "browser-guard", "release", "Gateway_Guard.exe"),
			filepath.Join("apps", "browser-guard", "release", "windows", "Gateway_Guard.exe"),
			filepath.Join("apps", "browser-guard", "dist", "YP_Raksha.exe"),
			filepath.Join("apps", "browser-guard", "dist", "Gateway_Guard.exe"),
			filepath.Join("release", "YP_Raksha.exe"),
			filepath.Join("release", "windows", "YP_Raksha.exe"),
			filepath.Join("release", "Gateway_Guard.exe"),
		},
		"YP_Raksha.exe": {
			filepath.Join("apps", "browser-guard", "release", "YP_Raksha.exe"),
			filepath.Join("apps", "browser-guard", "release", "windows", "YP_Raksha.exe"),
			filepath.Join("apps", "browser-guard", "release", "Gateway_Guard.exe"),
			filepath.Join("release", "YP_Raksha.exe"),
			filepath.Join("release", "windows", "YP_Raksha.exe"),
		},
		// macOS employee package (PyInstaller .app + install/uninstall scripts).
		"Gateway_Guard_macOS.zip": {
			filepath.Join("apps", "browser-guard", "release", "mac", "YP_Raksha_macOS.zip"),
			filepath.Join("apps", "browser-guard", "release", "YP_Raksha_macOS.zip"),
			filepath.Join("apps", "browser-guard", "release", "Gateway_Guard_macOS.zip"),
			filepath.Join("release", "mac", "YP_Raksha_macOS.zip"),
			filepath.Join("release", "YP_Raksha_macOS.zip"),
			filepath.Join("release", "Gateway_Guard_macOS.zip"),
			"/app/release/mac/YP_Raksha_macOS.zip",
			"/app/release/YP_Raksha_macOS.zip",
		},
		"YP_Raksha_macOS.zip": {
			filepath.Join("apps", "browser-guard", "release", "mac", "YP_Raksha_macOS.zip"),
			filepath.Join("apps", "browser-guard", "release", "YP_Raksha_macOS.zip"),
			filepath.Join("apps", "browser-guard", "release", "Gateway_Guard_macOS.zip"),
			filepath.Join("release", "mac", "YP_Raksha_macOS.zip"),
			filepath.Join("release", "YP_Raksha_macOS.zip"),
			"/app/release/mac/YP_Raksha_macOS.zip",
			"/app/release/YP_Raksha_macOS.zip",
		},
		// macOS product installer package (.pkg setup wizard)
		"Gateway_Guard_Setup.pkg": {
			filepath.Join("apps", "browser-guard", "release", "mac", "YP_Raksha_Setup.pkg"),
			filepath.Join("apps", "browser-guard", "release", "YP_Raksha_Setup.pkg"),
			filepath.Join("apps", "browser-guard", "release", "Gateway_Guard_Setup.pkg"),
			filepath.Join("release", "mac", "YP_Raksha_Setup.pkg"),
			filepath.Join("release", "YP_Raksha_Setup.pkg"),
			filepath.Join("release", "Gateway_Guard_Setup.pkg"),
			"/app/release/mac/YP_Raksha_Setup.pkg",
		},
		"YP_Raksha_Setup.pkg": {
			filepath.Join("apps", "browser-guard", "release", "mac", "YP_Raksha_Setup.pkg"),
			filepath.Join("apps", "browser-guard", "release", "YP_Raksha_Setup.pkg"),
			filepath.Join("apps", "browser-guard", "release", "Gateway_Guard_Setup.pkg"),
			filepath.Join("release", "mac", "YP_Raksha_Setup.pkg"),
			filepath.Join("release", "YP_Raksha_Setup.pkg"),
			"/app/release/mac/YP_Raksha_Setup.pkg",
		},
		"gateway_guard_config.json": {
			filepath.Join("apps", "browser-guard", "release", "gateway_guard_config.json"),
			filepath.Join("apps", "browser-guard", "release", "mac", "gateway_guard_config.json"),
			filepath.Join("apps", "browser-guard", "release", "mac-intel", "gateway_guard_config.json"),
			filepath.Join("apps", "browser-guard", "release", "mac-universal", "gateway_guard_config.json"),
			filepath.Join("apps", "browser-guard", "release", "windows", "gateway_guard_config.json"),
			filepath.Join("apps", "browser-guard", "config", "gateway_guard_config.json"),
			filepath.Join("apps", "browser-guard", "agent", "gateway_guard_config.json"),
			filepath.Join("release", "gateway_guard_config.json"),
			filepath.Join("release", "mac", "gateway_guard_config.json"),
			filepath.Join("release", "mac-intel", "gateway_guard_config.json"),
			filepath.Join("release", "mac-universal", "gateway_guard_config.json"),
			filepath.Join("release", "windows", "gateway_guard_config.json"),
			"/app/release/gateway_guard_config.json",
			"/app/apps/browser-guard/release/gateway_guard_config.json",
			"/app/gateway_guard_config.json",
		},
		"INSTALL_WINDOWS.txt": {
			filepath.Join("apps", "browser-guard", "release", "windows", "INSTALL_WINDOWS.txt"),
			filepath.Join("apps", "browser-guard", "release", "INSTALL_WINDOWS.txt"),
			filepath.Join("release", "windows", "INSTALL_WINDOWS.txt"),
			filepath.Join("release", "INSTALL_WINDOWS.txt"),
			"/app/release/windows/INSTALL_WINDOWS.txt",
			"/app/release/INSTALL_WINDOWS.txt",
			"/app/apps/browser-guard/release/INSTALL_WINDOWS.txt",
		},
		"INSTALL_MACOS.txt": {
			filepath.Join("apps", "browser-guard", "release", "mac", "INSTALL_MACOS.txt"),
			filepath.Join("apps", "browser-guard", "release", "INSTALL_MACOS.txt"),
			filepath.Join("release", "mac", "INSTALL_MACOS.txt"),
			filepath.Join("release", "INSTALL_MACOS.txt"),
			"/app/release/mac/INSTALL_MACOS.txt",
			"/app/release/INSTALL_MACOS.txt",
			"/app/apps/browser-guard/release/INSTALL_MACOS.txt",
		},
		"UNINSTALL_MACOS.txt": {
			filepath.Join("apps", "browser-guard", "release", "mac", "UNINSTALL_MACOS.txt"),
			filepath.Join("apps", "browser-guard", "release", "UNINSTALL_MACOS.txt"),
			filepath.Join("release", "mac", "UNINSTALL_MACOS.txt"),
			filepath.Join("release", "UNINSTALL_MACOS.txt"),
			"/app/release/mac/UNINSTALL_MACOS.txt",
			"/app/release/UNINSTALL_MACOS.txt",
			"/app/apps/browser-guard/release/UNINSTALL_MACOS.txt",
		},
		"EMPLOYEE_README_MAC.txt": {
			filepath.Join("apps", "browser-guard", "release", "mac", "EMPLOYEE_README_MAC.txt"),
			filepath.Join("apps", "browser-guard", "release", "EMPLOYEE_README_MAC.txt"),
			filepath.Join("apps", "browser-guard", "installer", "EMPLOYEE_README_MAC.txt"),
			filepath.Join("release", "mac", "EMPLOYEE_README_MAC.txt"),
			filepath.Join("release", "EMPLOYEE_README_MAC.txt"),
			"/app/release/mac/EMPLOYEE_README_MAC.txt",
			"/app/release/EMPLOYEE_README_MAC.txt",
			"/app/apps/browser-guard/release/EMPLOYEE_README_MAC.txt",
		},
		"Install_Gateway_Guard.command": {
			filepath.Join("apps", "browser-guard", "release", "mac", "Install_YP_Raksha.command"),
			filepath.Join("apps", "browser-guard", "release", "mac", "Install_Gateway_Guard.command"),
			filepath.Join("apps", "browser-guard", "release", "Install_Gateway_Guard.command"),
			filepath.Join("apps", "browser-guard", "installer", "Install_YP_Raksha.command"),
			filepath.Join("apps", "browser-guard", "installer", "Install_Gateway_Guard.command"),
			filepath.Join("release", "mac", "Install_YP_Raksha.command"),
			filepath.Join("release", "Install_Gateway_Guard.command"),
			"/app/release/mac/Install_YP_Raksha.command",
			"/app/release/Install_Gateway_Guard.command",
			"/app/apps/browser-guard/release/Install_Gateway_Guard.command",
		},
		"Uninstall_Gateway_Guard.command": {
			filepath.Join("apps", "browser-guard", "release", "mac", "Uninstall_YP_Raksha.command"),
			filepath.Join("apps", "browser-guard", "release", "mac", "Uninstall_Gateway_Guard.command"),
			filepath.Join("apps", "browser-guard", "release", "Uninstall_Gateway_Guard.command"),
			filepath.Join("apps", "browser-guard", "installer", "Uninstall_YP_Raksha.command"),
			filepath.Join("apps", "browser-guard", "installer", "Uninstall_Gateway_Guard.command"),
			filepath.Join("release", "mac", "Uninstall_YP_Raksha.command"),
			filepath.Join("release", "Uninstall_Gateway_Guard.command"),
			"/app/release/mac/Uninstall_YP_Raksha.command",
			"/app/release/Uninstall_Gateway_Guard.command",
			"/app/apps/browser-guard/release/Uninstall_Gateway_Guard.command",
		},
		"VERSION.txt": {
			filepath.Join("apps", "browser-guard", "release", "VERSION.txt"),
			filepath.Join("apps", "browser-guard", "release", "mac", "VERSION.txt"),
			filepath.Join("apps", "browser-guard", "release", "windows", "VERSION.txt"),
			filepath.Join("release", "VERSION.txt"),
			filepath.Join("release", "mac", "VERSION.txt"),
			"/app/release/VERSION.txt",
			"/app/apps/browser-guard/release/VERSION.txt",
		},
		"Update_Gateway_Guard.ps1": {
			filepath.Join("apps", "browser-guard", "release", "Update_Gateway_Guard.ps1"),
			filepath.Join("release", "Update_Gateway_Guard.ps1"),
			"/app/release/Update_Gateway_Guard.ps1",
			"/app/apps/browser-guard/release/Update_Gateway_Guard.ps1",
		},
		"Uninstall_Gateway_Guard.bat": {
			filepath.Join("apps", "browser-guard", "release", "Uninstall_Gateway_Guard.bat"),
			filepath.Join("apps", "browser-guard", "installer", "Uninstall_Gateway_Guard.bat"),
			filepath.Join("release", "Uninstall_Gateway_Guard.bat"),
			"/app/release/Uninstall_Gateway_Guard.bat",
			"/app/apps/browser-guard/release/Uninstall_Gateway_Guard.bat",
		},
		"Update_Gateway_Guard_macOS.command": {
			filepath.Join("apps", "browser-guard", "release", "Update_Gateway_Guard_macOS.command"),
			filepath.Join("release", "Update_Gateway_Guard_macOS.command"),
			"/app/release/Update_Gateway_Guard_macOS.command",
			"/app/apps/browser-guard/release/Update_Gateway_Guard_macOS.command",
		},
	}
}

// macZipHelperScripts are top-level helpers every macOS download must carry; they are
// added from release/ when an older Gateway_Guard_macOS.zip was built without them.
var macZipHelperScripts = []string{"Update_Gateway_Guard_macOS.command"}

// writeMacZipWithHelpers re-streams the macOS package without recompressing it, restores
// the executable bit that Windows-built ZIPs (Compress-Archive) drop on .command files and
// the .app binary, and appends any missing helper scripts from release/. A non-nil config
// replaces the top-level gateway_guard_config.json that the install script copies into place.
func writeMacZipWithHelpers(w io.Writer, zipPath string, config []byte) error {
	zr, err := zip.OpenReader(zipPath)
	if err != nil {
		if config != nil {
			return err
		}
		f, openErr := os.Open(zipPath)
		if openErr != nil {
			return openErr
		}
		defer f.Close()
		_, err = io.Copy(w, f)
		return err
	}
	defer zr.Close()
	zw := zip.NewWriter(w)
	present := make(map[string]bool, len(zr.File))
	var configNames []string
	for _, f := range zr.File {
		if config != nil && isGuardConfigZipName(f.Name) {
			configNames = append(configNames, f.Name)
			continue
		}
		present[f.Name] = true
		fh := f.FileHeader
		isExecutable := strings.HasSuffix(f.Name, ".command") || strings.Contains(f.Name, ".app/Contents/MacOS/")
		if isExecutable && !strings.HasSuffix(f.Name, "/") && fh.Mode()&os.ModeSymlink == 0 {
			fh.SetMode(0o755)
		}
		dst, err := zw.CreateRaw(&fh)
		if err != nil {
			return err
		}
		src, err := f.OpenRaw()
		if err != nil {
			return err
		}
		if _, err := io.Copy(dst, src); err != nil {
			return err
		}
	}
	for _, name := range macZipHelperScripts {
		if present[name] {
			continue
		}
		p, ok := findFirstExisting(browserAISetupCandidates()[name])
		if !ok {
			continue
		}
		data, err := os.ReadFile(p)
		if err != nil {
			continue
		}
		data = bytes.ReplaceAll(data, []byte("\r\n"), []byte("\n"))
		fh := &zip.FileHeader{Name: name, Method: zip.Deflate, Modified: time.Now()}
		fh.SetMode(0o755)
		entry, err := zw.CreateHeader(fh)
		if err != nil {
			return err
		}
		if _, err := entry.Write(data); err != nil {
			return err
		}
	}
	if config != nil {
		if len(configNames) == 0 {
			configNames = []string{guardConfigFileName}
		}
		seen := map[string]bool{}
		for _, name := range configNames {
			if seen[name] {
				continue
			}
			seen[name] = true
			fh := &zip.FileHeader{Name: name, Method: zip.Deflate, Modified: time.Now()}
			fh.SetMode(0o644)
			entry, err := zw.CreateHeader(fh)
			if err != nil {
				return err
			}
			if _, err := entry.Write(config); err != nil {
				return err
			}
		}
		if !seen[guardConfigFileName] {
			fh := &zip.FileHeader{Name: guardConfigFileName, Method: zip.Deflate, Modified: time.Now()}
			fh.SetMode(0o644)
			entry, err := zw.CreateHeader(fh)
			if err != nil {
				return err
			}
			if _, err := entry.Write(config); err != nil {
				return err
			}
		}
	}
	return zw.Close()
}

func isGuardConfigZipName(name string) bool {
	base := name
	if i := strings.LastIndexAny(name, `/\`); i >= 0 {
		base = name[i+1:]
	}
	return strings.EqualFold(base, guardConfigFileName)
}

// productRootsForRelease returns directories that may contain apps/browser-guard/release.
// go run . from transports/gateway-http must still find repo-root release zips.
func productRootsForRelease() []string {
	seen := map[string]bool{}
	var roots []string
	add := func(dir string) {
		dir = filepath.Clean(dir)
		if dir == "" || dir == "." {
			return
		}
		if abs, err := filepath.Abs(dir); err == nil {
			dir = abs
		}
		key := strings.ToLower(dir)
		if seen[key] {
			return
		}
		// Accept product root (…/apps/browser-guard exists) or browser-guard itself.
		if info, err := os.Stat(filepath.Join(dir, "apps", "browser-guard")); err == nil && info.IsDir() {
			seen[key] = true
			roots = append(roots, dir)
			return
		}
		if info, err := os.Stat(filepath.Join(dir, "release")); err == nil && info.IsDir() {
			base := strings.ToLower(filepath.Base(dir))
			if strings.Contains(base, "browser-guard") || strings.Contains(base, "raksha") {
				seen[key] = true
				roots = append(roots, dir)
			}
		}
	}

	if wd, err := os.Getwd(); err == nil {
		cur := wd
		for i := 0; i < 8; i++ {
			add(cur)
			parent := filepath.Dir(cur)
			if parent == cur {
				break
			}
			cur = parent
		}
	}
	if exe, err := os.Executable(); err == nil {
		cur := filepath.Dir(exe)
		for i := 0; i < 8; i++ {
			add(cur)
			parent := filepath.Dir(cur)
			if parent == cur {
				break
			}
			cur = parent
		}
	}
	// Relative anchors when cwd is transports/gateway-http
	add(filepath.Join("..", ".."))
	add(filepath.Join("..", "..", ".."))
	add(".")
	return roots
}

func findFirstExisting(candidates []string) (string, bool) {
	try := func(path string) (string, bool) {
		info, err := os.Stat(path)
		if err != nil || info.IsDir() || isGitLFSPointer(path, info.Size()) {
			return "", false
		}
		if abs, err := filepath.Abs(path); err == nil {
			return abs, true
		}
		return path, true
	}

	for _, candidate := range candidates {
		if p, ok := try(candidate); ok {
			return p, true
		}
	}
	// CWD may be transports/gateway-http — also resolve against product roots.
	for _, root := range productRootsForRelease() {
		for _, candidate := range candidates {
			if filepath.IsAbs(candidate) {
				continue
			}
			joined := filepath.Join(root, candidate)
			if p, ok := try(joined); ok {
				return p, true
			}
			// Candidate already starts with apps/browser-guard/… — also try release/ under browser-guard root.
			if base := filepath.Base(candidate); base != "" && base != candidate {
				alt := filepath.Join(root, "apps", "browser-guard", "release", base)
				if p, ok := try(alt); ok {
					return p, true
				}
				alt2 := filepath.Join(root, "release", base)
				if p, ok := try(alt2); ok {
					return p, true
				}
			}
		}
	}
	return "", false
}

// isGitLFSPointer reports a release binary checked out without `git lfs pull`: a ~130-byte
// text stub that would otherwise be shipped to employees as the installer.
func isGitLFSPointer(path string, size int64) bool {
	if size > 1024 {
		return false
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return false
	}
	return bytes.HasPrefix(data, []byte("version https://git-lfs.github.com/spec/"))
}

func readGuardReleaseVersion() string {
	for _, p := range []string{
		filepath.Join("apps", "browser-guard", "release", "VERSION.txt"),
		filepath.Join("release", "VERSION.txt"),
	} {
		data, err := os.ReadFile(p)
		if err != nil {
			continue
		}
		v := strings.TrimSpace(string(data))
		if v != "" {
			return v
		}
	}
	// Fallback: parse AGENT_VERSION / AGENT_VERSION_BAKED from source when VERSION.txt missing.
	for _, agentPy := range []string{
		filepath.Join("apps", "browser-guard", "agent", "agent_config.py"),
		filepath.Join("apps", "browser-guard", "agent", "gateway_agent.py"),
	} {
		data, err := os.ReadFile(agentPy)
		if err != nil {
			continue
		}
		for _, line := range strings.Split(string(data), "\n") {
			line = strings.TrimSpace(line)
			if (strings.HasPrefix(line, "AGENT_VERSION_BAKED") || strings.HasPrefix(line, "AGENT_VERSION")) && strings.Contains(line, "=") {
				parts := strings.SplitN(line, "=", 2)
				if len(parts) == 2 {
					v := strings.Trim(strings.TrimSpace(parts[1]), `"'`)
					if v != "" {
						return v
					}
				}
			}
		}
	}
	return ""
}

// readGuardMacReleaseVersion returns the version baked into the shipped macOS .app.
// Windows-only publishes may bump VERSION.txt ahead of the Darwin binary — Mac downloads
// must advertise the .app plist version so fleets do not enter an infinite update loop.
func readGuardMacReleaseVersion() string {
	// Current layout (release/mac/YP_Raksha.app — the same app inside the served
	// release/mac/YP_Raksha_macOS.zip) wins over the legacy release/Gateway_Guard.app.
	// A stale legacy .app left on the server used to pin every Mac at its old version.
	for _, p := range []string{
		filepath.Join("apps", "browser-guard", "release", "mac", "YP_Raksha.app", "Contents", "Info.plist"),
		filepath.Join("release", "mac", "YP_Raksha.app", "Contents", "Info.plist"),
		"/app/release/mac/YP_Raksha.app/Contents/Info.plist",
		filepath.Join("apps", "browser-guard", "release", "Gateway_Guard.app", "Contents", "Info.plist"),
		filepath.Join("release", "Gateway_Guard.app", "Contents", "Info.plist"),
	} {
		data, err := os.ReadFile(p)
		if err != nil {
			continue
		}
		text := string(data)
		marker := "<key>CFBundleShortVersionString</key>"
		idx := strings.Index(text, marker)
		if idx < 0 {
			continue
		}
		rest := text[idx+len(marker):]
		start := strings.Index(rest, "<string>")
		end := strings.Index(rest, "</string>")
		if start >= 0 && end > start {
			v := strings.TrimSpace(rest[start+len("<string>") : end])
			if v != "" {
				return v
			}
		}
	}
	// Sidecar written by package_macos.ps1
	for _, p := range []string{
		filepath.Join("apps", "browser-guard", "release", "mac", "YP_Raksha.app", "Contents", "Resources", "VERSION.txt"),
		filepath.Join("release", "mac", "YP_Raksha.app", "Contents", "Resources", "VERSION.txt"),
		filepath.Join("apps", "browser-guard", "release", "mac", "VERSION.txt"),
		filepath.Join("release", "mac", "VERSION.txt"),
		filepath.Join("apps", "browser-guard", "release", "Gateway_Guard.app", "Contents", "Resources", "VERSION.txt"),
		filepath.Join("release", "Gateway_Guard.app", "Contents", "Resources", "VERSION.txt"),
	} {
		data, err := os.ReadFile(p)
		if err != nil {
			continue
		}
		v := strings.TrimSpace(string(data))
		if v != "" {
			return v
		}
	}
	return readGuardReleaseVersion()
}

func fileModTime(path string) *time.Time {
	info, err := os.Stat(path)
	if err != nil {
		return nil
	}
	t := info.ModTime().UTC()
	return &t
}

func guardRebuildAvailable() bool {
	if _, ok := findFirstExisting([]string{
		filepath.Join("apps", "browser-guard", "scripts", "publish_fleet_packages.py"),
		filepath.Join("scripts", "publish_fleet_packages.py"),
	}); !ok {
		return false
	}
	for _, name := range []string{"python3", "python"} {
		if _, err := exec.LookPath(name); err == nil {
			return true
		}
	}
	return false
}

// guardPackageInfo describes the Guard packages this server currently serves to laptops.
func guardPackageInfo() map[string]any {
	info := map[string]any{
		"version":       readGuardReleaseVersion(),
		"mac_version":   readGuardMacReleaseVersion(),
		"windows_ready": false,
		"macos_ready":   false,
		"can_rebuild":   guardRebuildAvailable(),
		// Operator clarity: Browser AI tables run on config_store, not logs_store.
		"persistence_warning": "Browser AI data (targets, rules, agents, prompt/search logs, fleet) is stored on the config database — not the logs database. Include the config DB in backups and sizing.",
		"persistence_map_url": "/api/system/persistence",
	}
	if p, ok := findFirstExisting(append(
		browserAISetupCandidates()["YP_Raksha_Setup.exe"],
		append(browserAISetupCandidates()["YP_Raksha.exe"],
			filepath.Join("apps", "browser-guard", "release", "YP_Raksha_Windows.zip"),
			filepath.Join("release", "YP_Raksha_Windows.zip"),
			"/app/release/YP_Raksha_Windows.zip",
			filepath.Join("apps", "browser-guard", "release", "Gateway_Guard_Windows.zip"),
			filepath.Join("release", "Gateway_Guard_Windows.zip"),
			"/app/release/Gateway_Guard_Windows.zip",
		)...,
	)); ok {
		info["windows_ready"] = true
		info["windows_built_at"] = fileModTime(p)
	}
	if p, ok := findFirstExisting(append(
		browserAISetupCandidates()["YP_Raksha_macOS.zip"],
		filepath.Join("apps", "browser-guard", "release", "YP_Raksha_macOS.zip"),
		filepath.Join("release", "YP_Raksha_macOS.zip"),
		"/app/release/YP_Raksha_macOS.zip",
		filepath.Join("apps", "browser-guard", "release", "Gateway_Guard_macOS.zip"),
		filepath.Join("release", "Gateway_Guard_macOS.zip"),
		"/app/release/Gateway_Guard_macOS.zip",
	)); ok {
		info["macos_ready"] = true
		info["macos_built_at"] = fileModTime(p)
	}
	if p, ok := findFirstExisting(browserAISetupCandidates()["YP_Raksha_Decoupled_Suite.zip"]); ok {
		info["suite_ready"] = true
		info["suite_built_at"] = fileModTime(p)
	}
	_, srcOK := guardProxySourceDir()
	_, agentOK := guardAgentSourceDir()
	info["proxy_source_available"] = srcOK && agentOK
	if meta := loadPublishedGuardProxyBundle(); meta != nil {
		info["proxy_bundle"] = meta
	}
	return info
}

// publishProxyBundleSummary publishes the Guard code hot-update bundle and describes the outcome.
func publishProxyBundleSummary() (map[string]any, string) {
	meta, err := publishGuardProxyBundle()
	if err != nil {
		return map[string]any{"error": err.Error()}, "Guard code update NOT published: " + err.Error() + "."
	}
	guardEvents.broadcast(guardEventRebuild)
	return map[string]any{
		"sha256":         meta.SHA256,
		"published_at":   meta.PublishedAt,
		"files":          meta.Files,
		"guard_versions": meta.GuardVersions,
	}, "Guard code " + meta.SHA256[:8] + " published — online Guards on v" +
		strings.Join(meta.GuardVersions, " / v") + " switch to it within seconds (no reinstall)."
}

func (h *BrowserAIHandler) getSetupInfo(ctx *fasthttp.RequestCtx) {
	SendJSON(ctx, guardPackageInfo())
}

func (h *BrowserAIHandler) downloadSetupPackage(ctx *fasthttp.RequestCtx) {
	type zipAsset struct {
		name string
		path string
	}

	platform := strings.ToLower(strings.TrimSpace(string(ctx.QueryArgs().Peek("platform"))))
	if platform == "" {
		platform = strings.ToLower(strings.TrimSpace(string(ctx.QueryArgs().Peek("os"))))
	}
	path := string(ctx.Path())
	if strings.Contains(path, "download-windows") {
		platform = "windows"
	} else if strings.Contains(path, "download-mac") {
		platform = "mac"
	} else if strings.Contains(path, "download-extension") {
		platform = "extension"
	} else if strings.HasSuffix(path, ".crx") {
		platform = "crx"
	}
	if ctx.IsGet() && string(ctx.QueryArgs().Peek("build")) == "1" {
		h.buildAndServeSetupPackage(ctx, platform)
		return
	}

	setupPath, setupOK := findFirstExisting(browserAISetupCandidates()["Gateway_Guard_Setup.exe"])
	exePath, exeOK := findFirstExisting(browserAISetupCandidates()["Gateway_Guard.exe"])
	macZipPath, macZipOK := findFirstExisting(browserAISetupCandidates()["Gateway_Guard_macOS.zip"])
	winVer := readGuardReleaseVersion()
	macVer := readGuardMacReleaseVersion()

	suitePath, suiteOK := findFirstExisting(browserAISetupCandidates()["YP_Raksha_Decoupled_Suite.zip"])
	if platform == "all" || platform == "suite" || platform == "master" || platform == "" {
		if !suiteOK {
			SendError(ctx, fasthttp.StatusNotFound, "YP_Raksha_Decoupled_Suite.zip missing on server — run build_all.py / build_master_suite.py and place it under apps/browser-guard/release/")
			return
		}
		ctx.SetStatusCode(fasthttp.StatusOK)
		ctx.SetContentType("application/zip")
		ctx.Response.Header.Set("Content-Disposition", `attachment; filename="UnifAI_Guard_Suite.zip"`)
		if winVer != "" {
			setGuardVersionHeaders(ctx, winVer)
		}
		ctx.SendFile(suitePath)
		return
	}

	// 0. BROWSER EXTENSION DEDICATED DOWNLOAD (unpacked ZIP or CRX)
	if platform == "crx" {
		crxPath, crxOK := findFirstExisting([]string{
			filepath.Join("apps", "browser-guard", "release", "extension", "yp-raksha.crx"),
			filepath.Join("apps", "browser-guard", "release", "yp-raksha.crx"),
			filepath.Join("release", "extension", "yp-raksha.crx"),
			filepath.Join("release", "yp-raksha.crx"),
			"/app/release/extension/yp-raksha.crx",
			"/app/release/yp-raksha.crx",
		})
		if !crxOK {
			SendError(ctx, fasthttp.StatusNotFound, "No .crx extension found on server — package extensions first")
			return
		}
		ctx.SetStatusCode(fasthttp.StatusOK)
		ctx.SetContentType("application/x-chrome-extension")
		ctx.Response.Header.Set("Content-Disposition", `attachment; filename="yp-raksha.crx"`)
		if winVer != "" {
			setGuardVersionHeaders(ctx, winVer)
		}
		ctx.SendFile(crxPath)
		return
	}

	if platform == "extension" || platform == "ext" || platform == "browser-extension" {
		extZipPath, extOK := findFirstExisting([]string{
			filepath.Join("apps", "browser-guard", "release", "extension", "yp-raksha.zip"),
			filepath.Join("apps", "browser-guard", "release", "yp-raksha.zip"),
			filepath.Join("release", "extension", "yp-raksha.zip"),
			filepath.Join("release", "yp-raksha.zip"),
			"/app/release/extension/yp-raksha.zip",
			"/app/release/yp-raksha.zip",
		})
		if !extOK {
			SendError(ctx, fasthttp.StatusNotFound, "No Browser Extension package found on server — package extensions first")
			return
		}
		ctx.SetStatusCode(fasthttp.StatusOK)
		ctx.SetContentType("application/zip")
		ctx.Response.Header.Set("Content-Disposition", `attachment; filename="YP_Raksha_Extension.zip"`)
		if winVer != "" {
			setGuardVersionHeaders(ctx, winVer)
		}
		ctx.SendFile(extZipPath)
		return
	}

	// 1. MAC DEDICATED DOWNLOAD
	if platform == "mac" || platform == "macos" || platform == "darwin" {
		if !macZipOK {
			SendError(ctx, fasthttp.StatusNotFound, "No macOS Guard installer on server — upload Gateway_Guard_macOS.zip to apps/browser-guard/release/ (tools/upload_guard_release.ps1 or the 1Panel file manager)")
			return
		}
		cfg, ok := guardConfigForDownload(ctx)
		if !ok {
			return
		}
		ctx.SetStatusCode(fasthttp.StatusOK)
		ctx.SetContentType("application/zip")
		ctx.Response.Header.Set("Content-Disposition", `attachment; filename="YP_Raksha_macOS.zip"`)
		if macVer != "" {
			setGuardVersionHeaders(ctx, macVer)
		}
		ctx.SetBodyStreamWriter(func(w *bufio.Writer) {
			_ = writeMacZipWithHelpers(w, macZipPath, cfg)
			_ = w.Flush()
		})
		return
	}

	// 2. WINDOWS DEDICATED DOWNLOAD
	if platform == "windows" || platform == "win" {
		if !setupOK && !exeOK {
			SendError(ctx, fasthttp.StatusNotFound, "No Windows Guard installer on server — upload Gateway_Guard_Setup.exe or Gateway_Guard.exe to apps/browser-guard/release/ (tools/upload_guard_release.ps1 or the 1Panel file manager)")
			return
		}
		// Always ship BOTH when present: Setup (Inno install) + portable EXE.
		// INSTALL_WINDOWS.txt tells employees to prefer newer EXE if Setup is older.
		var winAssets []zipAsset
		if setupOK {
			winAssets = append(winAssets, zipAsset{name: "YP_Raksha_Setup.exe", path: setupPath})
		}
		if exeOK {
			winAssets = append(winAssets, zipAsset{name: "YP_Raksha.exe", path: exePath})
		}
		cfg, cfgOK := guardConfigForDownload(ctx)
		if !cfgOK {
			return
		}
		// Clean, concise ZIP: only main installer and server config (no cluttering text files or scripts)
		ctx.SetStatusCode(fasthttp.StatusOK)
		ctx.SetContentType("application/zip")
		ctx.Response.Header.Set("Content-Disposition", `attachment; filename="YP_Raksha_Windows.zip"`)
		if winVer != "" {
			setGuardVersionHeaders(ctx, winVer)
		}
		ctx.SetBodyStreamWriter(func(w *bufio.Writer) {
			zw := zip.NewWriter(w)
			for _, asset := range winAssets {
				data, err := os.ReadFile(asset.path)
				if err != nil {
					continue
				}
				entry, err := zw.Create(asset.name)
				if err != nil {
					continue
				}
				_, _ = entry.Write(data)
			}
			if entry, err := zw.Create(guardConfigFileName); err == nil {
				_, _ = entry.Write(cfg)
			}
			_ = zw.Close()
			_ = w.Flush()
		})
		return
	}

	// 3. COMBINED / LEGACY DOWNLOAD (when no platform specified)
	// Always include Setup + portable EXE when both exist (same as Windows ZIP).

	var assets []zipAsset
	if setupOK {
		assets = append(assets, zipAsset{name: "YP_Raksha_Setup.exe", path: setupPath})
	}
	if exeOK {
		assets = append(assets, zipAsset{name: "YP_Raksha.exe", path: exePath})
	}
	if macZipOK {
		assets = append(assets, zipAsset{name: "YP_Raksha_macOS.zip", path: macZipPath})
	}

	cfg, cfgOK := guardConfigForDownload(ctx)
	if !cfgOK {
		return
	}
	hasWindows := setupOK || exeOK
	hasMac := macZipOK
	if !hasWindows && !hasMac {
		SendError(ctx, fasthttp.StatusNotFound, "No Guard installer on server — add Gateway_Guard.exe / Gateway_Guard_Setup.exe and/or Gateway_Guard_macOS.zip under apps/browser-guard/release/")
		return
	}
	if len(assets) == 0 {
		SendError(ctx, fasthttp.StatusNotFound, "No Browser AI setup package files found on server")
		return
	}

	ctx.SetStatusCode(fasthttp.StatusOK)
	ctx.SetContentType("application/zip")
	ctx.Response.Header.Set("Content-Disposition", `attachment; filename="gateway-browser-ai-setup.zip"`)
	if winVer != "" {
		setGuardVersionHeaders(ctx, winVer)
	}
	ctx.SetBodyStreamWriter(func(w *bufio.Writer) {
		zw := zip.NewWriter(w)
		for _, asset := range assets {
			data, err := os.ReadFile(asset.path)
			if err != nil {
				continue
			}
			entry, err := zw.Create(asset.name)
			if err != nil {
				continue
			}
			_, _ = entry.Write(data)
		}
		if entry, err := zw.Create(guardConfigFileName); err == nil {
			_, _ = entry.Write(cfg)
		}
		_ = zw.Close()
		_ = w.Flush()
	})
}

// guardConfigForDownload builds the config the installer copies next to Guard so the
// laptop connects to this server (SERVER_DOMAIN) with this server's Guard secret.
func guardConfigForDownload(ctx *fasthttp.RequestCtx) ([]byte, bool) {
	cfg, err := freshGuardConfig()
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Guard package is missing this website's connection settings: "+err.Error())
		return nil, false
	}
	return cfg, true
}

// requireGuardAdmin allows only admin/sub_admin sessions when auth is enabled.
func (h *BrowserAIHandler) requireGuardAdmin(ctx *fasthttp.RequestCtx, forbiddenMsg string) bool {
	if h.configStore == nil {
		return true
	}
	authConfig, _ := h.configStore.GetAuthConfig(ctx)
	if authConfig == nil || !authConfig.IsEnabled {
		return true
	}
	token := sessionToken(ctx)
	if token == "" {
		SendError(ctx, fasthttp.StatusUnauthorized, "Unauthorized")
		return false
	}
	session, err := h.configStore.GetSession(ctx, token)
	if err != nil || session == nil || session.ExpiresAt.Before(time.Now()) || (session.Role != "admin" && session.Role != "sub_admin") {
		SendError(ctx, fasthttp.StatusForbidden, forbiddenMsg)
		return false
	}
	return true
}

// recordRebuild stores every Rebuild press in browser_guard_rebuild_logs and returns the row id.
func (h *BrowserAIHandler) recordRebuild(ctx *fasthttp.RequestCtx, started time.Time, status string, resp map[string]any, logTail string) string {
	h.ensureDB(ctx)
	if h.manager == nil {
		return ""
	}
	entry := &logstore.BrowserGuardRebuildLog{
		Status:      status,
		Log:         logTail,
		RequestedBy: auditInitiator(h.configStore, ctx),
		DurationMs:  time.Since(started).Milliseconds(),
	}
	entry.Mode, _ = resp["mode"].(string)
	entry.Version, _ = resp["version"].(string)
	entry.MacVersion, _ = resp["mac_version"].(string)
	entry.WindowsReady, _ = resp["windows_ready"].(bool)
	entry.MacosReady, _ = resp["macos_ready"].(bool)
	entry.Message, _ = resp["message"].(string)
	if b, ok := resp["proxy_bundle"].(map[string]any); ok {
		entry.BundleSHA, _ = b["sha256"].(string)
		entry.BundleFiles, _ = b["files"].(int)
		if v, ok := b["guard_versions"].([]string); ok {
			entry.GuardVersions = strings.Join(v, ",")
		}
		if e, ok := b["error"].(string); ok && e != "" && entry.Message == "" {
			entry.Message = e
		}
	}
	if err := h.manager.RecordGuardRebuild(ctx, entry); err != nil {
		if logger != nil {
			logger.Warn("rebuild history not saved: %v", err)
		}
		return ""
	}
	return entry.ID
}

func (h *BrowserAIHandler) getRebuildHistory(ctx *fasthttp.RequestCtx) {
	if !h.requireGuardAdmin(ctx, "Admin role required to view Guard rebuild history") {
		return
	}
	h.ensureDB(ctx)
	if h.manager == nil {
		SendJSON(ctx, map[string]any{"history": []any{}})
		return
	}
	limit, _ := strconv.Atoi(string(ctx.QueryArgs().Peek("limit")))
	rows, err := h.manager.ListGuardRebuilds(ctx, limit)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"history": rows})
}

// findGuardPython returns a Python that can actually run the Guard publish script.
// The repo venv is a Unix layout (bin/python is a 10-byte symlink). On Windows that
// file exists, so Stat succeeds, but CreateProcess rejects it.
func findGuardPython() string {
	candidates := []string{
		filepath.Join("apps", "browser-guard", ".venv-guard", "Scripts", "python.exe"),
		filepath.Join("apps", "browser-guard", ".venv-guard", "bin", "python"),
		"/opt/homebrew/bin/python3.12",
		"/opt/homebrew/bin/python3",
	}
	for _, name := range candidates {
		if pythonFileOK(name) {
			return name
		}
	}
	names := []string{"python3", "python"}
	if runtime.GOOS == "windows" {
		names = []string{"python", "python3"}
	}
	for _, name := range names {
		p, err := exec.LookPath(name)
		if err != nil {
			continue
		}
		if runtime.GOOS == "windows" && strings.Contains(strings.ToLower(p), `\windowsapps\`) {
			continue
		}
		return p
	}
	return ""
}

func pythonFileOK(path string) bool {
	info, err := os.Stat(path)
	if err != nil || info.IsDir() || info.Size() < 1024 {
		return false
	}
	if runtime.GOOS == "windows" && !strings.EqualFold(filepath.Ext(path), ".exe") {
		return false
	}
	return true
}

// applyFreshGuardConfigsFromEnv rewrites existing gateway_guard_config.json files from
// the running process environment (.env). Used when Python sync is unavailable (Docker image).
func applyFreshGuardConfigsFromEnv() (int, error) {
	cfg, err := freshGuardConfig()
	if err != nil {
		return 0, err
	}
	updated := 0
	seen := map[string]struct{}{}
	for _, path := range browserAISetupCandidates()[guardConfigFileName] {
		if path == "" {
			continue
		}
		if _, dup := seen[path]; dup {
			continue
		}
		seen[path] = struct{}{}
		if _, err := os.Stat(path); err != nil {
			// Only refresh configs that already exist — never create empty release stubs.
			continue
		}
		if err := os.WriteFile(path, cfg, 0o644); err != nil {
			continue
		}
		updated++
		// Drop stale encrypted sibling so Guard re-reads the fresh JSON values.
		_ = os.Remove(filepath.Join(filepath.Dir(path), "gateway_guard_config.enc"))
	}
	return updated, nil
}

// syncGuardConfigsFromEnv prefers the Python sync script (full docs/endpoint/config sweep).
// Falls back to Go freshGuardConfig writes when Python is not on the host.
func syncGuardConfigsFromEnv(workDir string) (string, error) {
	pythonBin := findGuardPython()
	syncScript, ok := findFirstExisting([]string{
		filepath.Join("apps", "browser-guard", "scripts", "sync_config_from_env.py"),
		filepath.Join(workDir, "apps", "browser-guard", "scripts", "sync_config_from_env.py"),
		filepath.Join("scripts", "sync_config_from_env.py"),
	})
	if ok && pythonBin != "" {
		abs := syncScript
		if a, err := filepath.Abs(syncScript); err == nil {
			abs = a
		}
		dir := workDir
		if dir == "" || dir == "." {
			// Prefer product root above apps/browser-guard/scripts
			scriptsDir := filepath.Dir(abs)
			bgDir := filepath.Dir(scriptsDir)
			appsDir := filepath.Dir(bgDir)
			candidate := filepath.Dir(appsDir)
			if info, err := os.Stat(filepath.Join(candidate, "apps", "browser-guard")); err == nil && info.IsDir() {
				dir = candidate
			}
		}
		cmd := exec.Command(pythonBin, abs)
		cmd.Dir = dir
		out, err := cmd.CombinedOutput()
		tail := strings.TrimSpace(string(out))
		if len(tail) > 2000 {
			tail = tail[len(tail)-2000:]
		}
		if err != nil {
			return tail, err
		}
		return "python sync_config_from_env.py\n" + tail, nil
	}
	n, err := applyFreshGuardConfigsFromEnv()
	if err != nil {
		return "", err
	}
	return "go freshGuardConfig updated " + strconv.Itoa(n) + " config file(s)", nil
}

func (h *BrowserAIHandler) rebuildSetupPackages(ctx *fasthttp.RequestCtx) {
	if !h.requireGuardAdmin(ctx, "Admin role required to rebuild Guard packages") {
		return
	}
	started := time.Now()

	_, winOK := findFirstExisting(append(
		browserAISetupCandidates()["Gateway_Guard_Setup.exe"],
		browserAISetupCandidates()["Gateway_Guard.exe"]...,
	))
	_, macOK := findFirstExisting(browserAISetupCandidates()["Gateway_Guard_macOS.zip"])

	syncLog, syncErr := syncGuardConfigsFromEnv(".")
	if syncErr != nil {
		h.recordRebuild(ctx, started, "failed", map[string]any{
			"mode":    "configure",
			"message": "Configure from .env failed: " + syncErr.Error(),
		}, syncLog)
		SendError(ctx, fasthttp.StatusBadRequest, "Configure from .env failed: "+syncErr.Error())
		return
	}

	publishScript, scriptOK := findFirstExisting([]string{
		filepath.Join("apps", "browser-guard", "scripts", "publish_fleet_packages.py"),
		filepath.Join("scripts", "publish_fleet_packages.py"),
	})
	pythonBin := findGuardPython()
	if !scriptOK || pythonBin == "" {
		// Docker runtime image ships prebuilt Guard binaries only (no Python / build tools):
		// configs already synced above; publish the proxy code hot-update and report installers.
		bundle, bundleMsg := publishProxyBundleSummary()
		resp := map[string]any{
			"status":        "success",
			"mode":          "prebuilt",
			"version":       readGuardReleaseVersion(),
			"mac_version":   readGuardMacReleaseVersion(),
			"windows_ready": winOK,
			"macos_ready":   macOK,
			"proxy_bundle":  bundle,
			"sync_log":      syncLog,
			"rebuilt_at":    time.Now().UTC().Format(time.RFC3339),
			"message": "Configured from .env. " + bundleMsg + " Installers served: v" + readGuardReleaseVersion() + ". " +
				"Only new Python packages or installer changes need a new version built on the build machine (Windows: scripts/publish_fleet_packages.py, macOS: make build-guard-mac).",
		}
		status := "success"
		if _, failed := bundle["error"]; failed {
			status = "failed"
		}
		resp["history_id"] = h.recordRebuild(ctx, started, status, resp, syncLog)
		SendJSON(ctx, resp)
		return
	}

	// Prefer repo root (parent of apps/) so relative release paths resolve even if the
	// process cwd is not the product root (common under Docker / service wrappers).
	workDir := "."
	if abs, err := filepath.Abs(publishScript); err == nil {
		// .../apps/browser-guard/scripts/publish_fleet_packages.py → product root
		scriptsDir := filepath.Dir(abs)
		bgDir := filepath.Dir(scriptsDir)
		appsDir := filepath.Dir(bgDir)
		candidate := filepath.Dir(appsDir)
		if info, err := os.Stat(filepath.Join(candidate, "apps", "browser-guard")); err == nil && info.IsDir() {
			workDir = candidate
		}
	}

	// Full Windows PyInstaller+Inno can take several minutes.
	absPublishScript := publishScript
	if abs, err := filepath.Abs(publishScript); err == nil {
		absPublishScript = abs
	}
	cmd := exec.Command(pythonBin, absPublishScript)
	cmd.Dir = workDir
	out, err := cmd.CombinedOutput()
	logTail := strings.TrimSpace(string(out))
	if len(logTail) > 4000 {
		logTail = logTail[len(logTail)-4000:]
	}
	if err != nil {
		msg := "Guard package publish failed"
		if logTail != "" {
			msg = msg + ": " + logTail
		} else {
			msg = msg + ": " + err.Error()
		}
		h.recordRebuild(ctx, started, "failed", map[string]any{
			"mode":        "rebuilt",
			"version":     readGuardReleaseVersion(),
			"mac_version": readGuardMacReleaseVersion(),
			"message":     "Guard package publish failed: " + err.Error(),
		}, logTail)
		SendError(ctx, fasthttp.StatusInternalServerError, msg)
		return
	}

	releaseVer := readGuardReleaseVersion()
	macVer := readGuardMacReleaseVersion()
	serverDomain := os.Getenv("SERVER_DOMAIN")
	if serverDomain == "" {
		serverDomain = gatewayEnv("BACKEND_URL")
	}

	_, winOK = findFirstExisting(append(
		browserAISetupCandidates()["Gateway_Guard_Setup.exe"],
		browserAISetupCandidates()["Gateway_Guard.exe"]...,
	))
	_, macOK = findFirstExisting(browserAISetupCandidates()["Gateway_Guard_macOS.zip"])
	bundle, bundleMsg := publishProxyBundleSummary()

	resp := map[string]any{
		"status":        "success",
		"mode":          "rebuilt",
		"version":       releaseVer,
		"mac_version":   macVer,
		"windows_ready": winOK,
		"macos_ready":   macOK,
		"proxy_bundle":  bundle,
		"server_domain": serverDomain,
		"sync_log":      syncLog,
		"rebuilt_at":    time.Now().UTC().Format(time.RFC3339),
		"log":           logTail,
		"message": "Configured from .env and published Guard packages for version " + releaseVer +
			". The proxy engine in the update is the encrypted bundle only. " +
			"Windows and macOS employees with Guard installed (matching guard_secret) silent-update on the next auto-update check. " +
			bundleMsg,
	}
	status := "success"
	if _, failed := bundle["error"]; failed {
		status = "failed"
	}
	resp["history_id"] = h.recordRebuild(ctx, started, status, resp, logTail)
	SendJSON(ctx, resp)
}

func (h *BrowserAIHandler) downloadSetupExe(ctx *fasthttp.RequestCtx) {
	reqPath := string(ctx.Path())
	targetName := "YP_Raksha_Setup.exe"
	candidateKey := "Gateway_Guard_Setup.exe"
	if strings.HasSuffix(reqPath, "YP_Raksha.exe") || strings.HasSuffix(reqPath, "Gateway_Guard.exe") {
		targetName = "YP_Raksha.exe"
		candidateKey = "Gateway_Guard.exe"
	}

	setupPath, setupOK := findFirstExisting(browserAISetupCandidates()[candidateKey])
	if !setupOK {
		setupPath, setupOK = findFirstExisting(browserAISetupCandidates()["Gateway_Guard_Setup.exe"])
	}
	if !setupOK {
		setupPath, setupOK = findFirstExisting(browserAISetupCandidates()["Gateway_Guard.exe"])
	}
	if !setupOK {
		SendError(ctx, fasthttp.StatusNotFound, "Windows Guard installer (.exe) not found on server")
		return
	}
	ctx.Response.Header.Set("Content-Disposition", `attachment; filename="`+targetName+`"`)
	ctx.SendFile(setupPath)
}
