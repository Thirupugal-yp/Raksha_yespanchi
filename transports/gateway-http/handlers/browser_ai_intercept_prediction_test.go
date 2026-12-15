package handlers

import (
	"testing"

	"github.com/gateway/gateway/framework/logstore"
)


func TestUnscannedFileIsNotMarkedSafe(t *testing.T) {
	log := &logstore.BrowserAILog{
		Action:            "Allowed",
		RiskScore:         10,
		PredictiveRisk:    "LOW",
		PredictedCategory: "SAFE",
	}
	markUnscannedFilePrediction(log)
	if log.PredictedCategory != "UNSCANNED_FILE" || log.PredictiveRisk != "MEDIUM" || log.RiskScore != 50 {
		t.Fatalf("unscanned file was not labeled unknown: category=%s risk=%s score=%d", log.PredictedCategory, log.PredictiveRisk, log.RiskScore)
	}
}

func TestScanGuardWarningRemainsWarning(t *testing.T) {
	log := &logstore.BrowserAILog{}
	if !applyScanGuardPrediction(log, "Warned", "Warn rule") {
		t.Fatal("warning action was not handled")
	}
	if log.Action != "Warned" || log.PredictedCategory != "GUARD_RULE_WARNING" || log.PredictiveRisk != "LOW" || log.RiskScore != 40 {
		t.Fatalf("warning action was misclassified: action=%s category=%s risk=%s score=%d", log.Action, log.PredictedCategory, log.PredictiveRisk, log.RiskScore)
	}
}

func TestScanGuardHeldIsNotWarned(t *testing.T) {
	log := &logstore.BrowserAILog{}
	if !applyScanGuardPrediction(log, "Held", "") {
		t.Fatal("held action was not handled")
	}
	if log.Action != "Held" {
		t.Fatalf("held sibling must be Held, got %q", log.Action)
	}
	if log.PredictedCategory != "FILE_HELD_FULL_STOP" || log.PredictiveRisk != "LOW" {
		t.Fatalf("held misclassified: category=%s risk=%s", log.PredictedCategory, log.PredictiveRisk)
	}
	if log.RuleTriggered != "" {
		t.Fatalf("held must not carry a warn rule: %q", log.RuleTriggered)
	}
}

func TestUnknownScanGuardActionIsNotAllowed(t *testing.T) {
	log := &logstore.BrowserAILog{Action: "Blocked", PredictedCategory: "SECURITY_POLICY_VIOLATION"}
	if applyScanGuardPrediction(log, "unexpected", "") {
		t.Fatal("unknown scan action was accepted")
	}
	if log.Action != "Blocked" || log.PredictedCategory != "SECURITY_POLICY_VIOLATION" {
		t.Fatalf("unknown action changed the existing verdict: action=%s category=%s", log.Action, log.PredictedCategory)
	}
}


