package handlers

import "testing"

func TestAppGeneratedTextIsNotAPrompt(t *testing.T) {
	junk := []string{
		"You are a helpful assistant. You will be presented with a user prompt, and your job is to provide a short title",
		"Potential permissions policy violation: clipboard-write is not allowed in this document.",
	}
	for _, s := range junk {
		if !isAppGeneratedText(s) {
			t.Errorf("should be app text: %q", s)
		}
	}
	real := []string{"613002", "hi", "ithu ok na", "Write a short title for my essay about rivers"}
	for _, s := range real {
		if isAppGeneratedText(s) {
			t.Errorf("real prompt dropped: %q", s)
		}
	}
}
