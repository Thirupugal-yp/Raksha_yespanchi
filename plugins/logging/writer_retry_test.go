package logging

import (
	"context"
	"errors"
	"testing"
)

func TestRetryInsertRecoversFromTransientErrors(t *testing.T) {
	p := &LoggerPlugin{ctx: context.Background()}
	calls := 0
	err := p.retryInsert(func() error {
		calls++
		if calls < 3 {
			return errors.New("transient")
		}
		return nil
	})
	if err != nil || calls != 3 {
		t.Fatalf("err=%v calls=%d, want nil/3", err, calls)
	}
}

func TestRetryInsertGivesUpAfterMaxAttempts(t *testing.T) {
	p := &LoggerPlugin{ctx: context.Background()}
	calls := 0
	err := p.retryInsert(func() error { calls++; return errors.New("down") })
	if err == nil || calls != insertRetryAttempts {
		t.Fatalf("err=%v calls=%d, want error/%d", err, calls, insertRetryAttempts)
	}
}
