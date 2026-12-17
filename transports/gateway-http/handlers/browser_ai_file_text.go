package handlers

import (
	"strings"

	"github.com/bytedance/sonic"
	"github.com/valyala/fasthttp"
)

// browserAIFileTextPath receives the rest of a file's text. The Guard blocks a Send at the
// first Block rule match and logs what it has read so far, then finishes reading the file.
const browserAIFileTextPath = "/api/browser-ai/intercept-file-text"

func (h *BrowserAIHandler) completeFileText(ctx *fasthttp.RequestCtx) {
	if !h.verifyGuardSecurity(ctx) {
		return
	}
	var payload struct {
		LogID         string `json:"log_id"`
		AgentID       string `json:"agent_id"`
		ExtractedText string `json:"extracted_text"`
	}
	if err := sonic.Unmarshal(ctx.PostBody(), &payload); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid JSON payload")
		return
	}
	if strings.TrimSpace(payload.LogID) == "" || strings.TrimSpace(payload.ExtractedText) == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "log_id and extracted_text are required")
		return
	}
	h.ensureDB(ctx)
	if h.manager == nil || h.manager.GetDB() == nil {
		SendError(ctx, fasthttp.StatusServiceUnavailable, "Log database is not available")
		return
	}
	updated, err := h.manager.CompleteLogFileText(ctx, payload.LogID, payload.AgentID, payload.ExtractedText)
	if err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, err.Error())
		return
	}
	SendJSON(ctx, map[string]any{"status": "success", "updated": updated})
}
