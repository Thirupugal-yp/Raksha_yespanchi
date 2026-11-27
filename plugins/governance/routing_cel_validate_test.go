package governance

import "testing"

func TestValidateRoutingCELExpression(t *testing.T) {
	valid := []string{
		"",
		"   ",
		"true",
		`model == "gpt-4o"`,
		`provider == "openai" && request_type == "chat_completion"`,
		`headers["x-tier"] == "gold"`,
		`headers["X-Tier"] == "gold"`, // keys are normalised to lowercase
		`budget_used > 80.0`,
		`complexity_tier == "simple"`,
		`team_name.startsWith("eng")`,
	}
	for _, e := range valid {
		if err := ValidateRoutingCELExpression(e); err != nil {
			t.Errorf("expected %q to be valid, got: %v", e, err)
		}
	}

	invalid := []string{
		`model ==`,              // syntax error
		`nonexistent_var == 1`,  // undeclared variable
		`model + 1`,             // type error
		`model`,                 // not a boolean
		`"just a string"`,       // not a boolean
		`budget_used == "high"`, // double vs string
	}
	for _, e := range invalid {
		if err := ValidateRoutingCELExpression(e); err == nil {
			t.Errorf("expected %q to be rejected", e)
		}
	}
}
