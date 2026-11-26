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
