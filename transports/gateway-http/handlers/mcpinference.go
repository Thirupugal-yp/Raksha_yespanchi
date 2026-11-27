package handlers

import (
	"strings"

	"github.com/bytedance/sonic"
	"github.com/fasthttp/router"
	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/plugins/governance"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/valyala/fasthttp"
)

type MCPInferenceHandler struct {
	client *gateway.Gateway
	config *lib.Config
}

// NewMCPInferenceHandler creates a new MCP inference handler instance
func NewMCPInferenceHandler(client *gateway.Gateway, config *lib.Config) *MCPInferenceHandler {
	return &MCPInferenceHandler{
		client: client,
		config: config,
	}
}

// RegisterRoutes registers the MCP inference routes
func (h *MCPInferenceHandler) RegisterRoutes(r *router.Router, middlewares ...schemas.GatewayHTTPMiddleware) {
	r.POST("/v1/mcp/tool/execute", lib.ChainMiddlewares(h.executeTool, middlewares...))
}

// executeTool handles POST /v1/mcp/tool/execute - Execute MCP tool
func (h *MCPInferenceHandler) executeTool(ctx *fasthttp.RequestCtx) {
	if strings.TrimSpace(string(ctx.Request.Header.Peek("x-uf-api-key-id"))) != "" {
		if vk := governance.ParseVirtualKeyFromFastHTTPRequest(ctx); vk == nil || strings.TrimSpace(*vk) == "" {
			SendError(ctx, fasthttp.StatusForbidden, "Direct provider API keys cannot execute MCP tools; select a Virtual Key.")
			return
		}
	}
	// Check format query parameter
	format := strings.ToLower(string(ctx.QueryArgs().Peek("format")))
	switch format {
	case "chat", "":
		h.executeChatMCPTool(ctx)
	case "responses":
		h.executeResponsesMCPTool(ctx)
	default:
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid format value, must be 'chat' or 'responses'")
		return
	}
}

// executeChatMCPTool handles POST /v1/mcp/tool/execute?format=chat - Execute MCP tool
func (h *MCPInferenceHandler) executeChatMCPTool(ctx *fasthttp.RequestCtx) {
	var req schemas.ChatAssistantMessageToolCall
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}

	// Validate required fields
	if req.Function.Name == nil || *req.Function.Name == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Tool function name is required")
		return
	}

	// Convert context
	gatewayCtx, cancel := lib.ConvertToGatewayContext(ctx, h.config)
	defer cancel() // Ensure cleanup on function exit
	if gatewayCtx == nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Failed to convert context")
		return
	}

	// Execute MCP tool
	toolMessage, gatewayErr := h.client.ExecuteChatMCPTool(gatewayCtx, &req)
	if gatewayErr != nil {
		SendGatewayError(ctx, gatewayErr)
		return
	}

	// Send successful response
	SendJSON(ctx, toolMessage)
}

// executeResponsesMCPTool handles POST /v1/mcp/tool/execute?format=responses - Execute MCP tool
func (h *MCPInferenceHandler) executeResponsesMCPTool(ctx *fasthttp.RequestCtx) {
	var req schemas.ResponsesToolMessage
	if err := sonic.Unmarshal(ctx.PostBody(), &req); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid request payload")
		return
	}

	// Validate required fields
	if req.Name == nil || *req.Name == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "Tool function name is required")
		return
	}

	// Convert context
	gatewayCtx, cancel := lib.ConvertToGatewayContext(ctx, h.config)
	defer cancel() // Ensure cleanup on function exit
	if gatewayCtx == nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Failed to convert context")
		return
	}

	// Execute MCP tool
	toolMessage, gatewayErr := h.client.ExecuteResponsesMCPTool(gatewayCtx, &req)
	if gatewayErr != nil {
		SendGatewayError(ctx, gatewayErr)
		return
	}

	// Send successful response
	SendJSON(ctx, toolMessage)
}
