package gateway

import (
	"context"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
)

type pinningTestPlugin struct {
	name          string
	onPreRequest  func(ctx *schemas.GatewayContext, req *schemas.GatewayRequest)
}

func (p *pinningTestPlugin) GetName() string { return p.name }
func (p *pinningTestPlugin) Cleanup() error  { return nil }

func (p *pinningTestPlugin) PreRequestHook(ctx *schemas.GatewayContext, req *schemas.GatewayRequest) error {
	if p.onPreRequest != nil {
		p.onPreRequest(ctx, req)
	}
	return nil
}

func (p *pinningTestPlugin) PreLLMHook(_ *schemas.GatewayContext, req *schemas.GatewayRequest) (*schemas.GatewayRequest, *schemas.LLMPluginShortCircuit, error) {
	return req, nil, nil
}

func (p *pinningTestPlugin) PostLLMHook(_ *schemas.GatewayContext, resp *schemas.GatewayResponse, err *schemas.GatewayError) (*schemas.GatewayResponse, *schemas.GatewayError, error) {
	return resp, err, nil
}

func newTestPipeline(plugins ...schemas.LLMPlugin) *PluginPipeline {
	return &PluginPipeline{
		llmPlugins:     plugins,
		logger:         NewNoOpLogger(),
		tracer:         &schemas.NoOpTracer{},
		preHookErrors:  make([]error, 0),
		postHookErrors: make([]error, 0),
	}
}

func TestRunPreRequestHooks_PromotesPromptPinnedVirtualKeyBeforeDownstreamPlugins(t *testing.T) {
	var seenVKInDownstream string
	promptsStage := &pinningTestPlugin{
		name: "prompts",
		onPreRequest: func(ctx *schemas.GatewayContext, _ *schemas.GatewayRequest) {
			// Restricted writes are blocked inside PreRequestHook; writing directly to
			// GatewayContextKeyVirtualKey must not be relied on by plugins.
			ctx.SetValue(schemas.GatewayContextKeyPromptPinnedVirtualKey, "sk-uf-prompt-vk")
		},
	}
	governanceStage := &pinningTestPlugin{
		name: "governance",
		onPreRequest: func(ctx *schemas.GatewayContext, _ *schemas.GatewayRequest) {
			seenVKInDownstream, _ = ctx.Value(schemas.GatewayContextKeyVirtualKey).(string)
		},
	}

	ctx := schemas.NewGatewayContext(context.Background(), time.Time{})
	req := &schemas.GatewayRequest{RequestType: schemas.ChatCompletionRequest}
	newTestPipeline(promptsStage, governanceStage).RunPreRequestHooks(ctx, req)

	if seenVKInDownstream != "sk-uf-prompt-vk" {
		t.Fatalf("downstream PreRequestHook saw virtual key %q, want %q", seenVKInDownstream, "sk-uf-prompt-vk")
	}
	if got, _ := ctx.Value(schemas.GatewayContextKeyVirtualKey).(string); got != "sk-uf-prompt-vk" {
		t.Fatalf("final GatewayContextKeyVirtualKey = %q, want %q", got, "sk-uf-prompt-vk")
	}
	if _, stillSet := ctx.Value(schemas.GatewayContextKeyPromptPinnedVirtualKey).(string); stillSet {
		t.Fatalf("expected temporary PromptPinnedVirtualKey to be cleared")
	}
}

func TestRunPreRequestHooks_PromptPinsRespectCallerAndRoutingPrecedence(t *testing.T) {
	t.Run("caller virtual key wins over prompt pin", func(t *testing.T) {
		promptsStage := &pinningTestPlugin{
			name: "prompts",
			onPreRequest: func(ctx *schemas.GatewayContext, _ *schemas.GatewayRequest) {
				ctx.SetValue(schemas.GatewayContextKeyPromptPinnedVirtualKey, "sk-uf-prompt-vk")
			},
		}
		ctx := schemas.NewGatewayContext(context.Background(), time.Time{})
		ctx.SetValue(schemas.GatewayContextKeyVirtualKey, "sk-uf-caller")
		newTestPipeline(promptsStage).RunPreRequestHooks(ctx, &schemas.GatewayRequest{})

		if got, _ := ctx.Value(schemas.GatewayContextKeyVirtualKey).(string); got != "sk-uf-caller" {
			t.Fatalf("caller virtual key overwritten: got %q", got)
		}
	})

	t.Run("caller api key prevents prompt VK override", func(t *testing.T) {
		promptsStage := &pinningTestPlugin{
			name: "prompts",
			onPreRequest: func(ctx *schemas.GatewayContext, _ *schemas.GatewayRequest) {
				ctx.SetValue(schemas.GatewayContextKeyPromptPinnedVirtualKey, "sk-uf-prompt-vk")
			},
		}
		ctx := schemas.NewGatewayContext(context.Background(), time.Time{})
		ctx.SetValue(schemas.GatewayContextKeyAPIKeyID, "caller-key-1")
		newTestPipeline(promptsStage).RunPreRequestHooks(ctx, &schemas.GatewayRequest{})

		if got, _ := ctx.Value(schemas.GatewayContextKeyVirtualKey).(string); got != "" {
			t.Fatalf("expected empty virtual key when caller API key set, got %q", got)
		}
	})

	t.Run("prompt api key promotes when unset but routing pin wins", func(t *testing.T) {
		promptsStage := &pinningTestPlugin{
			name: "prompts",
			onPreRequest: func(ctx *schemas.GatewayContext, _ *schemas.GatewayRequest) {
				ctx.SetValue(schemas.GatewayContextKeyPromptPinnedAPIKeyID, "prompt-key-1")
			},
		}
		ctx := schemas.NewGatewayContext(context.Background(), time.Time{})
		newTestPipeline(promptsStage).RunPreRequestHooks(ctx, &schemas.GatewayRequest{})
		if got, _ := ctx.Value(schemas.GatewayContextKeyAPIKeyID).(string); got != "prompt-key-1" {
			t.Fatalf("expected prompt API key promotion, got %q", got)
		}

		routingStage := &pinningTestPlugin{
			name: "governance",
			onPreRequest: func(ctx *schemas.GatewayContext, _ *schemas.GatewayRequest) {
				ctx.SetValue(schemas.GatewayContextKeyRoutingPinnedAPIKeyID, "routing-key-1")
			},
		}
		ctx2 := schemas.NewGatewayContext(context.Background(), time.Time{})
		newTestPipeline(promptsStage, routingStage).RunPreRequestHooks(ctx2, &schemas.GatewayRequest{})
		if got, _ := ctx2.Value(schemas.GatewayContextKeyAPIKeyID).(string); got != "routing-key-1" {
			t.Fatalf("expected routing key to override prompt pin, got %q", got)
		}
	})
}

func chatReq(provider schemas.ModelProvider, model string) *schemas.GatewayRequest {
	return &schemas.GatewayRequest{
		RequestType: schemas.ChatCompletionRequest,
		ChatRequest: &schemas.GatewayChatRequest{Provider: provider, Model: model},
	}
}

func TestRunPreRequestHooks_CallerKeyPinDroppedWhenRoutedToAnotherProvider(t *testing.T) {
	reroute := func(provider schemas.ModelProvider, model string) *pinningTestPlugin {
		return &pinningTestPlugin{
			name: "governance",
			onPreRequest: func(_ *schemas.GatewayContext, req *schemas.GatewayRequest) {
				req.SetProvider(provider)
				req.SetModel(model)
			},
		}
	}

	t.Run("provider changed: caller key id and name pins are dropped", func(t *testing.T) {
		ctx := schemas.NewGatewayContext(context.Background(), time.Time{})
		ctx.SetValue(schemas.GatewayContextKeyAPIKeyID, "openai-key-1")
		ctx.SetValue(schemas.GatewayContextKeyAPIKeyName, "my-openai-key")
		newTestPipeline(reroute("anthropic", "claude")).RunPreRequestHooks(ctx, chatReq("openai", "gpt-4o"))
		if got, _ := ctx.Value(schemas.GatewayContextKeyAPIKeyID).(string); got != "" {
			t.Fatalf("expected key id pin dropped after cross-provider re-route, got %q", got)
		}
		if got, _ := ctx.Value(schemas.GatewayContextKeyAPIKeyName).(string); got != "" {
			t.Fatalf("expected key name pin dropped after cross-provider re-route, got %q", got)
		}
	})

	t.Run("same provider, different model: pin is kept", func(t *testing.T) {
		ctx := schemas.NewGatewayContext(context.Background(), time.Time{})
		ctx.SetValue(schemas.GatewayContextKeyAPIKeyID, "openai-key-1")
		newTestPipeline(reroute("openai", "gpt-4o-mini")).RunPreRequestHooks(ctx, chatReq("openai", "gpt-4o"))
		if got, _ := ctx.Value(schemas.GatewayContextKeyAPIKeyID).(string); got != "openai-key-1" {
			t.Fatalf("pin must survive a same-provider re-route, got %q", got)
		}
	})

	t.Run("no plugin changes anything: pin is kept", func(t *testing.T) {
		ctx := schemas.NewGatewayContext(context.Background(), time.Time{})
		ctx.SetValue(schemas.GatewayContextKeyAPIKeyID, "openai-key-1")
		newTestPipeline(&pinningTestPlugin{name: "noop"}).RunPreRequestHooks(ctx, chatReq("openai", "gpt-4o"))
		if got, _ := ctx.Value(schemas.GatewayContextKeyAPIKeyID).(string); got != "openai-key-1" {
			t.Fatalf("pin must survive when nothing re-routes, got %q", got)
		}
	})

	t.Run("routing target pins a key on the new provider: that pin wins", func(t *testing.T) {
		stage := &pinningTestPlugin{
			name: "governance",
			onPreRequest: func(ctx *schemas.GatewayContext, req *schemas.GatewayRequest) {
				req.SetProvider("anthropic")
				ctx.SetValue(schemas.GatewayContextKeyRoutingPinnedAPIKeyID, "anthropic-key-9")
			},
		}
		ctx := schemas.NewGatewayContext(context.Background(), time.Time{})
		ctx.SetValue(schemas.GatewayContextKeyAPIKeyID, "openai-key-1")
		newTestPipeline(stage).RunPreRequestHooks(ctx, chatReq("openai", "gpt-4o"))
		if got, _ := ctx.Value(schemas.GatewayContextKeyAPIKeyID).(string); got != "anthropic-key-9" {
			t.Fatalf("expected routing pin to win, got %q", got)
		}
	})
}
