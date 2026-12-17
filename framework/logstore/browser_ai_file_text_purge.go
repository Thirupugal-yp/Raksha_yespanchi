package logstore

import (
	"bytes"
	"context"
	"encoding/json"
	"log"
	"strings"
	"time"

	"github.com/gateway/gateway/framework/dbdialect"
)

const fileTextPurgeBatch = 100

// PurgeFileTextBefore removes file content (extracted text and embedded images) from prompt
// log rows older than cutoff. The row itself stays: file name, typed prompt, user, action and
// rule. It returns how many rows were cleaned.
func (m *BrowserAIManager) PurgeFileTextBefore(ctx context.Context, cutoff time.Time) (int, error) {
	db := m.GetDB()
	if db == nil {
		return 0, nil
	}
	dialect := ""
	if db.Dialector != nil {
		dialect = db.Dialector.Name()
	}
	cleaned, lastID := 0, ""
	defer func() {
		if cleaned > 0 {
			m.invalidateLogsPage()
		}
	}()
	for {
		var rows []BrowserAILog
		q := db.WithContext(ctx).Model(&BrowserAILog{}).Select("id", "metadata").
			Where("timestamp < ?", cutoff).
			Where(dbdialect.NonEmptyColumn(dialect, "attachment_name")).
			Where("(metadata LIKE ? OR metadata LIKE ? OR metadata LIKE ?)",
				`%"extracted_text"%`, `%"upload_images"%`, `%"files"%`)
		if lastID != "" {
			q = q.Where("id > ?", lastID)
		}
		if err := q.Order("id").Limit(fileTextPurgeBatch).Find(&rows).Error; err != nil {
			return cleaned, err
		}
		for _, row := range rows {
			lastID = row.ID
			meta, changed, err := stripFileContent(row.Metadata)
			if err != nil {
				log.Printf("[BrowserAI] file text of log %s not purged, metadata is not valid JSON: %v", row.ID, err)
				continue
			}
			if !changed {
				continue
			}
			if err := db.WithContext(ctx).Model(&BrowserAILog{}).Where("id = ?", row.ID).
				UpdateColumn("metadata", meta).Error; err != nil {
				return cleaned, err
			}
			m.forgetRecentFileText(row.ID, meta)
			cleaned++
		}
		if len(rows) < fileTextPurgeBatch {
			return cleaned, nil
		}
	}
}

// forgetRecentFileText updates the in-memory copy, which a later merge could write back.
func (m *BrowserAIManager) forgetRecentFileText(id, meta string) {
	m.promptPersistMu.Lock()
	defer m.promptPersistMu.Unlock()
	for i := range m.recentPromptLogs {
		if m.recentPromptLogs[i].ID == id {
			m.recentPromptLogs[i].Metadata = meta
		}
	}
}

// stripFileContent drops the metadata fields that hold what was inside the file.
func stripFileContent(raw string) (string, bool, error) {
	dec := json.NewDecoder(bytes.NewReader([]byte(raw)))
	dec.UseNumber() // keep large ids exact
	var meta map[string]any
	if err := dec.Decode(&meta); err != nil {
		return raw, false, err
	}
	changed := false
	drop := func(obj map[string]any, keys ...string) {
		for _, k := range keys {
			if _, ok := obj[k]; ok {
				delete(obj, k)
				changed = true
			}
		}
	}
	drop(meta, "extracted_text", "upload_images")
	delete(meta, "file_text_partial") // text still on its way must not be added back
	if files, ok := meta["files"].([]any); ok {
		for _, f := range files {
			if obj, ok := f.(map[string]any); ok {
				drop(obj, "text", "base64", "extracted_text")
			}
		}
	}
	if !changed {
		return raw, false, nil
	}
	meta["file_content_expired"] = true
	out, err := json.Marshal(meta)
	return string(out), err == nil, err
}

// CompleteLogFileText replaces the partial file text of a log row with the whole text. It only
// touches a row its own agent logged as partial, and never one whose file content expired.
func (m *BrowserAIManager) CompleteLogFileText(ctx context.Context, logID, agentID, text string) (bool, error) {
	db := m.GetDB()
	if db == nil {
		return false, nil
	}
	var row BrowserAILog
	res := db.WithContext(ctx).Where("id = ?", strings.TrimSpace(logID)).Limit(1).Find(&row)
	if res.Error != nil || res.RowsAffected == 0 || row.AgentID != strings.TrimSpace(agentID) {
		return false, res.Error
	}
	dec := json.NewDecoder(strings.NewReader(row.Metadata))
	dec.UseNumber() // keep large ids exact
	var meta map[string]any
	if err := dec.Decode(&meta); err != nil {
		return false, err
	}
	if partial, _ := meta["file_text_partial"].(bool); !partial || meta["file_content_expired"] == true {
		return false, nil
	}
	before, _ := meta["extracted_text"].(string)
	text = SanitizeDBString(text)
	meta["extracted_text"] = text
	delete(meta, "file_text_partial")
	out, err := json.Marshal(meta)
	if err != nil {
		return false, err
	}
	updates := map[string]any{"metadata": string(out)}
	if more := CountAccurateTokens(text) - CountAccurateTokens(before); more > 0 {
		prompt := row.PromptTokens + more
		updates["prompt_tokens"] = prompt
		updates["est_tokens"] = prompt
		updates["total_tokens"] = prompt + row.CompletionTokens
		updates["cost"] = CalculateBrowserAICost(row.Platform, "", prompt, row.CompletionTokens, row.AudioDurationSec)
	}
	// The metadata match keeps a purge that ran meanwhile from being undone.
	upd := db.WithContext(ctx).Model(&BrowserAILog{}).
		Where("id = ? AND metadata LIKE ?", row.ID, `%"file_text_partial":true%`).Updates(updates)
	if upd.Error != nil || upd.RowsAffected == 0 {
		return false, upd.Error
	}
	m.forgetRecentFileText(row.ID, string(out))
	m.invalidateLogsPage()
	return true, nil
}
