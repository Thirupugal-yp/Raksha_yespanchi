package datasheet

import (
	"os"
	"path/filepath"
	"strings"
	"sync"
)

var (
	localSearchMu   sync.RWMutex
	localSearchDirs []string
)

// SetLocalSearchDirs registers extra directories (typically the gateway app dir)
// where file:// datasheets (pricing, model parameters, MCP library) are looked up
// when the URL's own path does not exist. Without this, a bare-metal install whose
// config lives in -app-dir (instead of ./configs or /app/configs) silently starts
// with an empty model catalog.
func SetLocalSearchDirs(dirs ...string) {
	cleaned := make([]string, 0, len(dirs))
	for _, d := range dirs {
		if d = strings.TrimSpace(d); d != "" {
			cleaned = append(cleaned, d)
		}
	}
	localSearchMu.Lock()
	localSearchDirs = cleaned
	localSearchMu.Unlock()
}

// LocalFileCandidates returns the fallback paths tried for a file:// datasheet
// named baseName, in priority order.
func LocalFileCandidates(baseName string) []string {
	out := []string{
		filepath.Join("configs", baseName),
		filepath.Join("..", "configs", baseName),
		filepath.Join("..", "..", "configs", baseName),
	}
	localSearchMu.RLock()
	dirs := append([]string(nil), localSearchDirs...)
	localSearchMu.RUnlock()
	if env := strings.TrimSpace(os.Getenv("APP_DIR")); env != "" {
		dirs = append(dirs, env)
	}
	for _, d := range dirs {
		out = append(out, filepath.Join(d, baseName), filepath.Join(d, "configs", baseName))
	}
	if exe, err := os.Executable(); err == nil {
		dir := filepath.Dir(exe)
		out = append(out, filepath.Join(dir, "configs", baseName), filepath.Join(dir, baseName))
	}
	return out
}
