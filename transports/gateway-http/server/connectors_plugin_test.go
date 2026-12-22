package server

import (
	"testing"

	"github.com/gateway/gateway/plugins/connectors"
	"github.com/gateway/gateway/transports/gateway-http/lib"
)

func TestCollectObservabilityPluginsIncludesConnectorsPlugin(t *testing.T) {
	cfg := &lib.Config{}
	plugin, err := connectors.Init()
	if err != nil {
		t.Fatalf("connectors.Init: %v", err)
	}
	if err := cfg.ReloadPlugin(plugin); err != nil {
		t.Fatalf("ReloadPlugin: %v", err)
	}

	s := &GatewayHTTPServer{Config: cfg}
	obs := s.CollectObservabilityPlugins()
	if len(obs) != 1 || obs[0].GetName() != connectors.PluginName {
		t.Fatalf("expected connectors plugin to be collected as ObservabilityPlugin, got %#v", obs)
	}
}
