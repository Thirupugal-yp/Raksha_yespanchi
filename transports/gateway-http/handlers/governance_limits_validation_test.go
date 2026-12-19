package handlers

import (
	"errors"
	"testing"

	configstoreTables "github.com/gateway/gateway/framework/configstore/tables"
)

func i64(v int64) *int64   { return &v }
func str(v string) *string { return &v }

func TestValidateBudgetRejectionsAreClientErrors(t *testing.T) {
	bad := []configstoreTables.TableBudget{
		{MaxLimit: -1, ResetDuration: "1h"},
		{MaxLimit: 1, ResetDuration: ""},
		{MaxLimit: 1, ResetDuration: "banana"},
	}
	for i := range bad {
		err := validateBudget(&bad[i])
		var bre *badRequestError
		if err == nil || !errors.As(err, &bre) {
			t.Errorf("case %d: expected *badRequestError (HTTP 400), got %v", i, err)
		}
	}
	if err := validateBudget(&configstoreTables.TableBudget{MaxLimit: 0, ResetDuration: "1h"}); err != nil {
		t.Fatalf("zero budget rejected: %v", err)
	}
	if err := validateBudget(&configstoreTables.TableBudget{MaxLimit: 0.0001, ResetDuration: "1h"}); err != nil {
		t.Fatalf("valid budget rejected: %v", err)
	}
}

func TestValidateRateLimitRejectionsAreClientErrors(t *testing.T) {
	bad := []configstoreTables.TableRateLimit{
		{TokenMaxLimit: i64(-5), TokenResetDuration: str("1m")},
		{TokenMaxLimit: i64(10)}, // missing reset duration
		{RequestMaxLimit: i64(-1), RequestResetDuration: str("1m")},
		{RequestMaxLimit: i64(3), RequestResetDuration: str("nope")},
	}
	for i := range bad {
		err := validateRateLimit(&bad[i])
		var bre *badRequestError
		if err == nil || !errors.As(err, &bre) {
			t.Errorf("case %d: expected *badRequestError (HTTP 400), got %v", i, err)
		}
	}
	zero := configstoreTables.TableRateLimit{TokenMaxLimit: i64(0), TokenResetDuration: str("1m"), RequestMaxLimit: i64(0), RequestResetDuration: str("1m")}
	if err := validateRateLimit(&zero); err != nil {
		t.Fatalf("zero rate limit rejected: %v", err)
	}
	ok := configstoreTables.TableRateLimit{TokenMaxLimit: i64(200), TokenResetDuration: str("1m"), RequestMaxLimit: i64(3), RequestResetDuration: str("1m")}
	if err := validateRateLimit(&ok); err != nil {
		t.Fatalf("valid rate limit rejected: %v", err)
	}
}
