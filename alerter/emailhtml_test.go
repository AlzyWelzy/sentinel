package main

import (
	"encoding/json"
	"strings"
	"testing"
	"time"
)

// roundTrip is what the outbox does to an event: JSON in, JSON out.
func roundTrip(t *testing.T, m message) message {
	t.Helper()
	b, err := json.Marshal(m.Event)
	if err != nil {
		t.Fatal(err)
	}
	m.Event = nil
	if err := json.Unmarshal(b, &m.Event); err != nil {
		t.Fatal(err)
	}
	return m
}

func TestAlertEmailShowsTheOrganisationsTime(t *testing.T) {
	m := roundTrip(t, message{Text: "Acknowledge (stops escalation): https://x/ack\n", Event: map[string]any{
		"type": "alert", "severity": "critical", "summary": "Disk above 90% on <b>web</b>",
		"condition": "Disk is 95%", "hostname": "<script>alert(1)</script>", "rule_name": "Disk",
		"at": "2026-11-19T13:00:00Z", "timezone": "Asia/Kolkata", "url": "https://x/incidents/1",
	}})
	h := renderHTML(m)
	if !strings.Contains(h, "Thu 19 Nov 2026, 6:30 PM IST") {
		t.Fatal("time not in the organisation's zone")
	}
	if strings.Contains(h, "<script>alert(1)") || strings.Contains(h, "<b>web</b>") {
		t.Fatal("hostname or summary not escaped")
	}
	if !strings.Contains(h, `href="https://x/ack"`) || strings.Contains(h, "console") {
		t.Fatal("acknowledge link missing, or the old console wording is back")
	}
}

func TestEscalationEmailKeepsItsStepThroughTheOutbox(t *testing.T) {
	e := &evaluator{}
	opened := time.Date(2026, 11, 19, 10, 0, 0, 0, time.UTC)
	m := roundTrip(t, e.escalationMessage(escalation{
		IncidentID: "i", Summary: "Server not reporting", Hostname: "db-1", RuleName: "Down",
		OpenedAt: opened, Level: 1, Steps: 3, Timezone: "America/New_York",
	}, opened.Add(65*time.Minute)))
	h := renderHTML(m)
	for _, want := range []string{"Escalated · step 2", "Unacknowledged for", "1h 5m", "Thu 19 Nov 2026, 5:00 AM EST"} {
		if !strings.Contains(h, want) {
			t.Fatalf("missing %q", want)
		}
	}
}

func TestResolvedEmailHasNoAcknowledge(t *testing.T) {
	h := renderHTML(message{Text: "Acknowledge (stops escalation): https://x/ack\n", Event: map[string]any{
		"type": "alert_resolved", "summary": "Disk fine", "at": "2026-11-19T13:00:00Z", "timezone": "Nope/Unknown",
	}})
	if strings.Contains(h, "https://x/ack") || !strings.Contains(h, "Cleared") || !strings.Contains(h, "1:00 PM UTC") {
		t.Fatal("resolved email wrong")
	}
}

func TestLocalTimeNamesOffsetOnlyZones(t *testing.T) {
	got := localTime(time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC), "Asia/Dubai")
	if !strings.HasSuffix(got, "+04 (Asia/Dubai)") {
		t.Fatal(got)
	}
}

func TestGroupedEmailListsEachServer(t *testing.T) {
	a := hostDownItem("1", "a", "email", "alert_firing", "web1").Payload
	a.Event["url"] = "https://app/incidents/abc"
	m := roundTrip(t, mergeHostDown(a, hostDownItem("2", "a", "email", "alert_firing", "<b>web2</b>").Payload))
	h := renderHTML(m)
	if strings.Count(h, `class="d-bad"`) < 2 || !strings.Contains(h, "&lt;b&gt;web2&lt;/b&gt;") {
		t.Fatal("servers not listed one per row, or not escaped")
	}
	if strings.Contains(h, "Server or check") || strings.Contains(h, ">Details<") {
		t.Fatal("the host list is shown twice")
	}
	if !strings.Contains(h, `href="https://app/incidents"`) || !strings.Contains(h, "View incidents") {
		t.Fatal("grouped email should link to the incident list")
	}
}

func TestVerificationEmailShowsTheCode(t *testing.T) {
	h := renderHTML(message{Subject: "[Sentinel] Your verification code", Text: "Your code is {{code}}.", Code: "042917",
		Event: map[string]any{"type": "verification", "channel_id": "c"}})
	if !strings.Contains(h, ">042917</div>") || !strings.Contains(h, "expires in 30 minutes") {
		t.Fatal("code missing")
	}
	if renderHTML(message{Event: map[string]any{"type": "verification"}}) != "" {
		t.Fatal("a verification email without its code must stay plain")
	}
}

func TestTestEmailKeepsItsParagraphs(t *testing.T) {
	h := renderHTML(message{Subject: "[Sentinel] TEST: Disk <full>", Text: "This is a test of “Disk”.\n\nNothing is wrong.",
		Event: map[string]any{"type": "test", "rule_id": "r"}})
	for _, want := range []string{"<title>TEST: Disk &lt;full&gt;</title>", ">Nothing is wrong.</p>", "This is a test of “Disk”."} {
		if !strings.Contains(h, want) {
			t.Fatalf("missing %q", want)
		}
	}
}

func TestEmailsShareOneLayout(t *testing.T) {
	for _, h := range []string{
		renderHTML(message{Event: map[string]any{"type": "alert_firing", "summary": "x"}}),
		renderHTML(message{Code: "1", Event: map[string]any{"type": "verification"}}),
		renderHTML(message{Text: "t", Event: map[string]any{"type": "test"}}),
	} {
		if !strings.Contains(h, "prefers-color-scheme:dark") || !strings.Contains(h, `class="card"`) || strings.Contains(h, "#7c3aed") {
			t.Fatal("not on the shared calm layout")
		}
	}
}
