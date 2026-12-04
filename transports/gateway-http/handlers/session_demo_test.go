package handlers

import (
	"strings"
	"testing"

	"github.com/gateway/gateway/framework/configstore/tables"
)

func TestDemoPlainLineStripsHeaderBreaks(t *testing.T) {
	got := demoPlainLine("Ada\r\nBcc: x@y.com", 120)
	if strings.ContainsAny(got, "\r\n") {
		t.Fatalf("newline remained: %q", got)
	}
	if got != "Ada Bcc: x@y.com" {
		t.Fatalf("got %q", got)
	}
}

func TestDemoNotesKeepsLineBreaksAndDropsControls(t *testing.T) {
	got := demoNotes("line\r\n two\x00", 2000)
	if strings.Contains(got, "\r") || strings.Contains(got, "\x00") {
		t.Fatalf("control char remained: %q", got)
	}
	if !strings.Contains(got, "\n") {
		t.Fatalf("expected a newline, got %q", got)
	}
}

func TestDemoEmailCheckRejectsBareAt(t *testing.T) {
	if isValidEmail("a@b") {
		t.Fatal("expected a@b to be rejected")
	}
	if !isValidEmail("jane@company.com") {
		t.Fatal("expected jane@company.com to be accepted")
	}
}

func TestDemoAdminNotifyEmailUsesSettingsMailboxNotSMTPUsername(t *testing.T) {
	if got := demoAdminNotifyEmail(nil); got != "" {
		t.Fatalf("nil config: got %q", got)
	}
	smtpRow := &tables.TableSMTPConfig{
		Enabled:   true,
		Username:  "thirupugals2003@gmail.com",
		FromEmail: "security@company.com",
	}
	if got := demoAdminNotifyEmail(smtpRow); got != "security@company.com" {
		t.Fatalf("smtp from_email: got %q", got)
	}
	smtpRow.FromEmail = ""
	if got := demoAdminNotifyEmail(smtpRow); got != "" {
		t.Fatalf("empty from_email must not fall back to username: got %q", got)
	}
	outlookRow := &tables.TableSMTPConfig{
		OutlookEnabled: true,
		Username:       "thirupugals2003@gmail.com",
		FromEmail:      "ignored@company.com",
		OutlookEmail:   "ops@company.com",
	}
	if got := demoAdminNotifyEmail(outlookRow); got != "ops@company.com" {
		t.Fatalf("outlook mailbox: got %q", got)
	}
}
