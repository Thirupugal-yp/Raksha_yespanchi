package bedrock

import (
	"testing"

	"github.com/gateway/gateway/core/schemas"
)

func TestRuntimeModelURL(t *testing.T) {
	tests := []struct {
		baseURL string
		want    string
	}{
		{"", "https://bedrock-runtime.us-east-1.amazonaws.com/model/anthropic.claude/converse"},
		{"https://vpce-123.bedrock-runtime.us-east-1.vpce.amazonaws.com", "https://vpce-123.bedrock-runtime.us-east-1.vpce.amazonaws.com/model/anthropic.claude/converse"},
		{"bedrock-proxy.internal/", "https://bedrock-proxy.internal/model/anthropic.claude/converse"},
		{"https://bedrock-proxy.internal/model/", "https://bedrock-proxy.internal/model/anthropic.claude/converse"},
	}
	for _, tt := range tests {
		p := &BedrockProvider{networkConfig: schemas.NetworkConfig{BaseURL: tt.baseURL}}
		if got := p.runtimeModelURL("us-east-1", "anthropic.claude/converse"); got != tt.want {
			t.Fatalf("runtimeModelURL with base %q = %q, want %q", tt.baseURL, got, tt.want)
		}
	}
}
