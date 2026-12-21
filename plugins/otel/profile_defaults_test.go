package otel

import (
	"encoding/json"
	"testing"
)

func TestProfileTLSVerificationDefaults(t *testing.T) {
	for _, tc := range []struct {
		name     string
		data     string
		insecure bool
	}{
		{"omitted", `{}`, false},
		{"explicit secure", `{"insecure":false}`, false},
		{"explicit insecure", `{"insecure":true}`, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var profile Profile
			if err := json.Unmarshal([]byte(tc.data), &profile); err != nil {
				t.Fatal(err)
			}
			if profile.Insecure != tc.insecure {
				t.Fatalf("insecure = %v, want %v", profile.Insecure, tc.insecure)
			}
		})
	}
}
