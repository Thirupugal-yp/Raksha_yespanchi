package handlers

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime"
	"net/http"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/configstore"
	"github.com/gateway/gateway/framework/objectstore"
	"github.com/google/uuid"
	"github.com/valyala/fasthttp"
)

const (
	promptRepoLibraryPrefix       = "prompt-repo/file-library/"
	promptRepoLibraryMaxFileBytes = 50 << 20
	promptRepoLibraryMaxBodyBytes = promptRepoLibraryMaxFileBytes + (1 << 20)
	promptRepoLibraryDefaultLimit = 50
	promptRepoLibraryMaxLimit     = 200
)

type promptRepoLibraryFile struct {
	ID        string    `json:"id"`
	Filename  string    `json:"filename"`
	MimeType  string    `json:"mime_type"`
	SizeBytes int64     `json:"size_bytes"`
	Source    string    `json:"source"`
	CreatedAt time.Time `json:"created_at"`
}

type promptRepoLibraryListResponse struct {
	Files  []promptRepoLibraryFile `json:"files"`
	Total  int                     `json:"total"`
	Limit  int                     `json:"limit"`
	Offset int                     `json:"offset"`
}

func promptRepoLibraryOwnerID(ctx *fasthttp.RequestCtx, store configstore.ConfigStore) string {
	if userID, ok := ctx.UserValue(schemas.GatewayContextKeyUserID).(string); ok && strings.TrimSpace(userID) != "" {
		return strings.TrimSpace(userID)
	}
	return requestSessionUserID(ctx, store)
}

func promptRepoLibraryOwnerKey(ownerID string) string {
	hash := sha256.Sum256([]byte(ownerID))
	return hex.EncodeToString(hash[:])
}

func (h *PromptRepoFileHandler) libraryPrefix(ownerID string) string {
	return promptRepoLibraryPrefix + promptRepoLibraryOwnerKey(ownerID) + "/"
}

func (h *PromptRepoFileHandler) libraryObjectKey(ownerID, id, part string) string {
	return h.libraryPrefix(ownerID) + id + "/" + part
}

func promptRepoLibraryLocalRoot() (string, error) {
	if configured := strings.TrimSpace(os.Getenv("PROMPT_REPO_FILE_LIBRARY_DIR")); configured != "" {
		return filepath.Abs(filepath.Clean(configured))
	}
	root, err := os.UserConfigDir()
	if err != nil {
		return "", fmt.Errorf("could not locate persistent application storage: %w", err)
	}
	return filepath.Join(root, "unifai", "prompt-repo", "files"), nil
}

func (h *PromptRepoFileHandler) libraryLocalOwnerDir(ownerID string) (string, error) {
	root, err := promptRepoLibraryLocalRoot()
	if err != nil {
		return "", err
	}
	return filepath.Join(root, promptRepoLibraryOwnerKey(ownerID)), nil
}

func (h *PromptRepoFileHandler) libraryLocalEntryDir(ownerID, id string) (string, error) {
	if _, err := uuid.Parse(id); err != nil {
		return "", errors.New("invalid file id")
	}
	ownerDir, err := h.libraryLocalOwnerDir(ownerID)
	if err != nil {
		return "", err
	}
	return filepath.Join(ownerDir, id), nil
}

func (h *PromptRepoFileHandler) saveLibraryFile(
	ctx context.Context,
	ownerID string,
	filename string,
	mimeType string,
	data []byte,
	source string,
) (*promptRepoLibraryFile, error) {
	if strings.TrimSpace(ownerID) == "" {
		return nil, errors.New("user identity is required")
	}
	if len(data) == 0 || len(data) > promptFileMaxBytes {
		return nil, errors.New("file is empty or exceeds the 60 MB library limit")
	}
	filename = safePromptRepoFilename(filename, "txt")
	if filename == "" {
		return nil, errors.New("filename is invalid")
	}
	if mimeType == "" || mimeType == "application/octet-stream" {
		if inferred := mime.TypeByExtension(filepath.Ext(filename)); inferred != "" {
			mimeType = inferred
		} else {
			mimeType = http.DetectContentType(data[:min(len(data), 512)])
		}
	}
	if source != "generated" {
		source = "uploaded"
	}

	entry := &promptRepoLibraryFile{
		ID:        uuid.NewString(),
		Filename:  filename,
		MimeType:  mimeType,
		SizeBytes: int64(len(data)),
		Source:    source,
		CreatedAt: time.Now().UTC(),
	}
	metadata, err := json.Marshal(entry)
	if err != nil {
		return nil, fmt.Errorf("could not encode file metadata: %w", err)
	}

	if h.objects() != nil {
		contentKey := h.libraryObjectKey(ownerID, entry.ID, "content.bin")
		metadataKey := h.libraryObjectKey(ownerID, entry.ID, "metadata.json")
		if err := h.objects().Put(ctx, contentKey, data, map[string]string{"owner": promptRepoLibraryOwnerKey(ownerID), "source": source}); err != nil {
			return nil, fmt.Errorf("could not save file content: %w", err)
		}
		if err := h.objects().Put(ctx, metadataKey, metadata, map[string]string{"owner": promptRepoLibraryOwnerKey(ownerID)}); err != nil {
			_ = h.objects().Delete(ctx, contentKey)
			return nil, fmt.Errorf("could not save file metadata: %w", err)
		}
		return entry, nil
	}

	entryDir, err := h.libraryLocalEntryDir(ownerID, entry.ID)
	if err != nil {
		return nil, err
	}
	if err := os.MkdirAll(entryDir, 0o700); err != nil {
		return nil, fmt.Errorf("could not create library storage: %w", err)
	}
	if err := os.WriteFile(filepath.Join(entryDir, "content.bin"), data, 0o600); err != nil {
		_ = os.RemoveAll(entryDir)
		return nil, fmt.Errorf("could not save file content: %w", err)
	}
	if err := os.WriteFile(filepath.Join(entryDir, "metadata.json"), metadata, 0o600); err != nil {
		_ = os.RemoveAll(entryDir)
		return nil, fmt.Errorf("could not save file metadata: %w", err)
	}
	return entry, nil
}

func (h *PromptRepoFileHandler) loadLibraryMetadata(ctx context.Context, ownerID, id string) (*promptRepoLibraryFile, error) {
	if _, err := uuid.Parse(id); err != nil {
		return nil, errors.New("file not found")
	}
	var data []byte
	if h.objects() != nil {
		var err error
		data, err = h.objects().Get(ctx, h.libraryObjectKey(ownerID, id, "metadata.json"))
		if err != nil {
			return nil, errors.New("file not found")
		}
	} else {
		entryDir, err := h.libraryLocalEntryDir(ownerID, id)
		if err != nil {
			return nil, errors.New("file not found")
		}
		data, err = os.ReadFile(filepath.Join(entryDir, "metadata.json"))
		if err != nil {
			return nil, errors.New("file not found")
		}
	}
	var entry promptRepoLibraryFile
	if err := json.Unmarshal(data, &entry); err != nil || entry.ID != id || entry.Filename == "" {
		return nil, errors.New("file metadata is invalid")
	}
	return &entry, nil
}

func (h *PromptRepoFileHandler) loadLibraryContent(ctx context.Context, ownerID, id string) ([]byte, error) {
	if _, err := uuid.Parse(id); err != nil {
		return nil, errors.New("file not found")
	}
	if h.objects() != nil {
		data, err := h.objects().Get(ctx, h.libraryObjectKey(ownerID, id, "content.bin"))
		if err != nil {
			return nil, errors.New("file not found")
		}
		return data, nil
	}
	entryDir, err := h.libraryLocalEntryDir(ownerID, id)
	if err != nil {
		return nil, errors.New("file not found")
	}
	data, err := os.ReadFile(filepath.Join(entryDir, "content.bin"))
	if err != nil {
		return nil, errors.New("file not found")
	}
	return data, nil
}

func (h *PromptRepoFileHandler) listPromptRepoLibraryFiles(ctx context.Context, ownerID string) ([]promptRepoLibraryFile, error) {
	entries := make([]promptRepoLibraryFile, 0)
	if h.objects() != nil {
		objects, err := h.objects().ListByPrefix(ctx, h.libraryPrefix(ownerID))
		if err != nil {
			return nil, fmt.Errorf("could not list saved files: %w", err)
		}
		for _, object := range objects {
			if !strings.HasSuffix(object.Key, "/metadata.json") {
				continue
			}
			data, err := h.objects().Get(ctx, object.Key)
			if err != nil {
				continue
			}
			var entry promptRepoLibraryFile
			if json.Unmarshal(data, &entry) == nil && entry.ID != "" && entry.Filename != "" {
				if _, err := uuid.Parse(entry.ID); err == nil {
					entries = append(entries, entry)
				}
			}
		}
	} else {
		ownerDir, err := h.libraryLocalOwnerDir(ownerID)
		if err != nil {
			return nil, err
		}
		children, err := os.ReadDir(ownerDir)
		if errors.Is(err, os.ErrNotExist) {
			return entries, nil
		}
		if err != nil {
			return nil, fmt.Errorf("could not list saved files: %w", err)
		}
		for _, child := range children {
			if !child.IsDir() {
				continue
			}
			data, err := os.ReadFile(filepath.Join(ownerDir, child.Name(), "metadata.json"))
			if err != nil {
				continue
			}
			var entry promptRepoLibraryFile
			if json.Unmarshal(data, &entry) == nil && entry.ID == child.Name() && entry.Filename != "" {
				if _, err := uuid.Parse(entry.ID); err == nil {
					entries = append(entries, entry)
				}
			}
		}
	}
	sort.Slice(entries, func(i, j int) bool {
		if entries[i].CreatedAt.Equal(entries[j].CreatedAt) {
			return entries[i].ID > entries[j].ID
		}
		return entries[i].CreatedAt.After(entries[j].CreatedAt)
	})
	return entries, nil
}

func (h *PromptRepoFileHandler) listLibraryFiles(ctx *fasthttp.RequestCtx) {
	ownerID := promptRepoLibraryOwnerID(ctx, h.config.ConfigStore)
	if ownerID == "" {
		SendError(ctx, fasthttp.StatusUnauthorized, "Sign in to access your saved files.")
		return
	}
	limit := promptRepoLibraryDefaultLimit
	if raw := strings.TrimSpace(string(ctx.QueryArgs().Peek("limit"))); raw != "" {
		if value, err := strconv.Atoi(raw); err == nil {
			limit = value
		}
	}
	if limit < 1 {
		limit = 1
	}
	if limit > promptRepoLibraryMaxLimit {
		limit = promptRepoLibraryMaxLimit
	}
	offset := 0
	if raw := strings.TrimSpace(string(ctx.QueryArgs().Peek("offset"))); raw != "" {
		if value, err := strconv.Atoi(raw); err == nil && value > 0 {
			offset = value
		}
	}
	files, err := h.listPromptRepoLibraryFiles(ctx, ownerID)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "Saved files could not be loaded.")
		return
	}
	search := strings.ToLower(strings.TrimSpace(string(ctx.QueryArgs().Peek("search"))))
	if search != "" {
		filtered := files[:0]
		for _, file := range files {
			if strings.Contains(strings.ToLower(file.Filename), search) {
				filtered = append(filtered, file)
			}
		}
		files = filtered
	}
	total := len(files)
	if offset > total {
		offset = total
	}
	end := min(offset+limit, total)
	SendJSON(ctx, promptRepoLibraryListResponse{Files: files[offset:end], Total: total, Limit: limit, Offset: offset})
}

func (h *PromptRepoFileHandler) uploadLibraryFile(ctx *fasthttp.RequestCtx) {
	ownerID := promptRepoLibraryOwnerID(ctx, h.config.ConfigStore)
	if ownerID == "" {
		SendError(ctx, fasthttp.StatusUnauthorized, "Sign in to save files in your library.")
		return
	}
	if len(ctx.PostBody()) > promptRepoLibraryMaxBodyBytes {
		SendError(ctx, fasthttp.StatusRequestEntityTooLarge, "A file cannot exceed the 50 MB Files section upload limit.")
		return
	}
	fileHeader, err := ctx.FormFile("file")
	if err != nil || fileHeader == nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Choose a file to upload.")
		return
	}
	if fileHeader.Size <= 0 || fileHeader.Size > promptRepoLibraryMaxFileBytes {
		SendError(ctx, fasthttp.StatusRequestEntityTooLarge, "A file cannot exceed the 50 MB Files section upload limit.")
		return
	}
	file, err := fileHeader.Open()
	if err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "The selected file could not be read.")
		return
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, promptRepoLibraryMaxFileBytes+1))
	if err != nil || len(data) == 0 || len(data) > promptRepoLibraryMaxFileBytes {
		SendError(ctx, fasthttp.StatusBadRequest, "The selected file is empty or could not be read.")
		return
	}
	mimeType := fileHeader.Header.Get("Content-Type")
	entry, err := h.saveLibraryFile(ctx, ownerID, fileHeader.Filename, mimeType, data, "uploaded")
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "The file could not be saved in your Files section.")
		return
	}
	SendJSON(ctx, map[string]any{"file": entry})
}

func (h *PromptRepoFileHandler) downloadLibraryFile(ctx *fasthttp.RequestCtx) {
	ownerID := promptRepoLibraryOwnerID(ctx, h.config.ConfigStore)
	if ownerID == "" {
		SendError(ctx, fasthttp.StatusUnauthorized, "Sign in to access your saved files.")
		return
	}
	id := promptRepoRouteValue(ctx, "id")
	entry, err := h.loadLibraryMetadata(ctx, ownerID, id)
	if err != nil {
		SendError(ctx, fasthttp.StatusNotFound, "Saved file not found.")
		return
	}
	data, err := h.loadLibraryContent(ctx, ownerID, id)
	if err != nil || len(data) == 0 {
		SendError(ctx, fasthttp.StatusNotFound, "Saved file content is unavailable.")
		return
	}
	contentType := entry.MimeType
	if contentType == "" {
		contentType = mime.TypeByExtension(filepath.Ext(entry.Filename))
	}
	if contentType == "" {
		contentType = "application/octet-stream"
	}
	disposition := "attachment"
	if string(ctx.QueryArgs().Peek("inline")) == "1" &&
		(contentType == "application/pdf" || contentType == "image/png" || contentType == "image/jpeg" || contentType == "image/gif" || contentType == "image/webp") {
		disposition = "inline"
	}
	contentDisposition := mime.FormatMediaType(disposition, map[string]string{"filename": entry.Filename})
	if contentDisposition == "" {
		contentDisposition = `attachment; filename="download.bin"`
	}
	ctx.SetContentType(contentType)
	ctx.Response.Header.Set("Content-Disposition", contentDisposition)
	ctx.Response.Header.Set("Cache-Control", "private, no-store")
	ctx.Response.Header.Set("X-Content-Type-Options", "nosniff")
	ctx.SetStatusCode(fasthttp.StatusOK)
	ctx.SetBody(data)
}

func (h *PromptRepoFileHandler) deleteLibraryFile(ctx *fasthttp.RequestCtx) {
	ownerID := promptRepoLibraryOwnerID(ctx, h.config.ConfigStore)
	if ownerID == "" {
		SendError(ctx, fasthttp.StatusUnauthorized, "Sign in to manage your saved files.")
		return
	}
	id := promptRepoRouteValue(ctx, "id")
	if _, err := h.loadLibraryMetadata(ctx, ownerID, id); err != nil {
		SendError(ctx, fasthttp.StatusNotFound, "Saved file not found.")
		return
	}
	if h.objects() != nil {
		if err := h.objects().DeleteBatch(ctx, []string{
			h.libraryObjectKey(ownerID, id, "content.bin"),
			h.libraryObjectKey(ownerID, id, "metadata.json"),
		}); err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Saved file could not be deleted.")
			return
		}
	} else {
		entryDir, err := h.libraryLocalEntryDir(ownerID, id)
		if err != nil {
			SendError(ctx, fasthttp.StatusBadRequest, "File id is invalid.")
			return
		}
		if err := os.RemoveAll(entryDir); err != nil {
			SendError(ctx, fasthttp.StatusInternalServerError, "Saved file could not be deleted.")
			return
		}
	}
	SendJSON(ctx, map[string]bool{"deleted": true})
}

// importLegacyLibraryFiles copies library files that older versions kept only on local disk
// (<root>/<owner-hash>/<file-id>/{content.bin,metadata.json}) into the database object store.
// It is idempotent: entries already present in the store are skipped, and local files are left
// untouched.
func (h *PromptRepoFileHandler) importLegacyLibraryFiles(store objectstore.ObjectStore) {
	root, err := promptRepoLibraryLocalRoot()
	if err != nil {
		return
	}
	owners, err := os.ReadDir(root)
	if err != nil {
		return
	}
	ctx := context.Background()
	for _, owner := range owners {
		if !owner.IsDir() {
			continue
		}
		entries, err := os.ReadDir(filepath.Join(root, owner.Name()))
		if err != nil {
			continue
		}
		for _, entry := range entries {
			if !entry.IsDir() {
				continue
			}
			if _, perr := uuid.Parse(entry.Name()); perr != nil {
				continue
			}
			for _, part := range []string{"content.bin", "metadata.json"} {
				key := promptRepoLibraryPrefix + owner.Name() + "/" + entry.Name() + "/" + part
				if _, gerr := store.Get(ctx, key); gerr == nil {
					continue
				}
				data, rerr := os.ReadFile(filepath.Join(root, owner.Name(), entry.Name(), part))
				if rerr != nil {
					continue
				}
				_ = store.Put(ctx, key, data, map[string]string{"owner": owner.Name(), "source": "legacy-disk-import"})
			}
		}
	}
}
