package main

import (
	"bytes"
	"fmt"
	"html/template"
	"os"
	"strings"
	"time"
)

// The HTML part of the alerter's own emails: alerts (firing, resolved,
// reminders, escalations, grouped "not reporting"), contact verification
// codes and tests. Same look as the web app (DESIGN.md): neutral surfaces,
// sentence case, a round dot and a soft label for status, colour only for
// status. Table layout and inline styles, so Gmail, Outlook, Apple Mail and
// phones agree; a <style> block adds dark mode where the client supports it
// and narrower padding on phones. The API's emails (account, digest,
// report) use the same layout from api/app/services/email_layout.py: keep
// the two in step.

// emailLogo is the mark beside "Sentinel" at the top of every email, served
// by the web app. Without PUBLIC_APP_URL the wordmark stands alone.
var emailLogo = func() string {
	if base := strings.TrimRight(os.Getenv("PUBLIC_APP_URL"), "/"); base != "" {
		return base + "/icons/icon-192.png"
	}
	return ""
}()

// tone is one status colour: the dot and label text, the label's tint, and
// the class that swaps both in dark mode.
type tone struct{ Name, Fg, Tint string }

var (
	toneBad  = tone{"bad", "#c81e1e", "#fbeaea"}
	toneWarn = tone{"warn", "#9a4a06", "#f7efe6"}
	toneOK   = tone{"ok", "#116b34", "#e8f2ec"}
	toneInfo = tone{"info", "#1f5bd6", "#eaf0fc"}
)

type emailPage struct {
	Title, Preheader, Label, Logo, Footer string

	Tone  tone
	Badge string
	// Summary is the heading; Lead the sentence under it.
	Summary, Lead string
	Facts         [][2]string
	Hosts         []string
	Detail        string
	Code          string
	Paragraphs    []string
	URL, AckURL   string
	// URLLabel is the main button's text.
	URLLabel string
}

// renderHTML builds the HTML part of an email from the message's event.
// Messages without an event (plain notes) have no HTML part, and a message
// that brings its own (reports, digests) keeps it.
func renderHTML(m message) string {
	if m.HTML != "" {
		return m.HTML
	}
	if m.Event == nil {
		return ""
	}
	str := func(k string) string { s, _ := m.Event[k].(string); return s }
	switch str("type") {
	case "verification":
		if m.Code == "" {
			return ""
		}
		return execute(emailPage{
			Title:     "Your verification code",
			Preheader: "Your Sentinel verification code is " + m.Code,
			Label:     "Contact verification",
			Summary:   "Your verification code",
			Lead:      "Enter this code in the dashboard to start receiving alerts at this address. It expires in 30 minutes.",
			Code:      m.Code,
			Paragraphs: []string{
				"If you didn't ask for this, ignore this email: nothing changes until the code is entered.",
			},
			Footer: "Sent by Sentinel because this address was added as an alert contact.",
		})
	case "test":
		paras := paragraphs(m.Text)
		title := strings.TrimSpace(strings.TrimPrefix(m.Subject, "[Sentinel]"))
		if title == "" {
			title = "Test notification"
		}
		return execute(emailPage{
			Title:      title,
			Preheader:  strings.Join(paras, " "),
			Label:      "Test",
			Tone:       toneInfo,
			Badge:      "Test",
			Summary:    title,
			Paragraphs: paras,
			Footer:     "Sent by Sentinel because someone sent a test to this contact. Nothing is wrong.",
		})
	}
	if m.Event["summary"] == nil {
		return ""
	}
	return execute(alertPage(m, str))
}

func alertPage(m message, str func(string) string) emailPage {
	kind := str("type")
	tz := str("timezone")
	t, badge := toneBad, "Critical"
	lead := str("condition")
	switch {
	case kind == "alert_resolved":
		t, badge = toneOK, "Resolved"
		if lead == "" {
			lead = "This problem has cleared. No action is needed."
		}
	case kind == "alert_reminder":
		badge = "Still open"
		if str("severity") == "warning" {
			t = toneWarn
		}
		if lead == "" {
			lead = "This alert is still open and nobody has acknowledged it. Acknowledge it to stop these reminders."
		}
	case kind == "alert_escalation":
		badge = "Escalated"
		// The event went through the outbox as JSON: numbers are floats.
		if step := number(m.Event["step"]); step > 0 {
			badge = fmt.Sprintf("Escalated · step %d", int(step))
		}
		if lead == "" {
			lead = "Nobody has acknowledged this alert yet, so it has been escalated to you."
		}
	case str("severity") == "warning":
		t, badge = toneWarn, "Warning"
	case str("severity") == "info":
		t, badge = toneInfo, "Notice"
	}
	hosts := strs(m.Event["hosts"])
	var facts [][2]string
	if h := str("hostname"); h != "" && len(hosts) == 0 {
		facts = append(facts, [2]string{"Server or check", h})
	}
	if r := str("rule_name"); r != "" {
		facts = append(facts, [2]string{"Rule", r})
	}
	if at, err := time.Parse(time.RFC3339, str("opened_at")); err == nil {
		facts = append(facts, [2]string{"Opened", localTime(at, tz)})
	}
	if d := str("unacked_for"); d != "" {
		if dur, err := time.ParseDuration(d); err == nil {
			facts = append(facts, [2]string{"Unacknowledged for", humanDuration(dur)})
		}
	}
	if at, err := time.Parse(time.RFC3339, str("at")); err == nil {
		label := "Time"
		if kind == "alert_resolved" {
			label = "Cleared"
		}
		facts = append(facts, [2]string{label, localTime(at, tz)})
	}
	detail := str("detail")
	if len(hosts) > 0 {
		detail = "" // the grouped email's detail is the host list, shown as a list
	}
	p := emailPage{
		Title:     str("summary"),
		Preheader: strings.TrimSpace(badge + ": " + str("summary")),
		Label:     "Monitoring alert",
		Tone:      t,
		Badge:     badge,
		Summary:   str("summary"),
		Lead:      lead,
		Facts:     facts,
		Hosts:     hosts,
		Detail:    detail,
		URL:       str("url"),
		URLLabel:  "View incident",
		Footer:    "Sent by Sentinel. Change who gets alerts under Contacts, and what alerts under Alert rules.",
	}
	if len(hosts) > 0 {
		p.URLLabel = "View incidents"
	}
	if kind != "alert_resolved" {
		p.AckURL = extractLink(m.Text, "Acknowledge (stops escalation): ")
		if p.AckURL != "" {
			p.Footer += " Acknowledging stops further escalation."
		}
	}
	return p
}

func execute(p emailPage) string {
	if p.Logo == "" {
		p.Logo = emailLogo
	}
	var buf bytes.Buffer
	if err := emailTemplate.Execute(&buf, p); err != nil {
		return ""
	}
	return buf.String()
}

// strs reads a list of strings from an event: []string before the outbox,
// []any after its JSON round trip.
func strs(v any) []string {
	switch l := v.(type) {
	case []string:
		return l
	case []any:
		out := make([]string, 0, len(l))
		for _, x := range l {
			if s, ok := x.(string); ok {
				out = append(out, s)
			}
		}
		return out
	}
	return nil
}

// paragraphs splits a plain-text body on blank lines.
func paragraphs(text string) []string {
	var out []string
	for _, p := range strings.Split(strings.ReplaceAll(text, "\r\n", "\n"), "\n\n") {
		if p = strings.TrimSpace(p); p != "" {
			out = append(out, p)
		}
	}
	return out
}

func number(v any) float64 {
	switch n := v.(type) {
	case float64:
		return n
	case int:
		return float64(n)
	}
	return 0
}

// localTime shows a moment in the organisation's timezone, falling back to
// UTC when the zone is unknown: "Tue 19 Nov 2026, 6:30 PM IST".
func localTime(t time.Time, tz string) string {
	loc, err := time.LoadLocation(tz)
	if err != nil || tz == "" {
		loc = time.UTC
	}
	t = t.In(loc)
	s := t.Format("Mon 2 Jan 2006, 3:04 PM MST")
	// Zones without a common abbreviation print an offset ("+04"); name them.
	if abbr := t.Format("MST"); strings.HasPrefix(abbr, "+") || strings.HasPrefix(abbr, "-") {
		s += " (" + loc.String() + ")"
	}
	return s
}

// humanDuration: "45m", "2h 5m", "3d 4h".
func humanDuration(d time.Duration) string {
	d = d.Round(time.Minute)
	days, hours, mins := int(d.Hours())/24, int(d.Hours())%24, int(d.Minutes())%60
	switch {
	case days > 0:
		return fmt.Sprintf("%dd %dh", days, hours)
	case hours > 0:
		return fmt.Sprintf("%dh %dm", hours, mins)
	}
	return fmt.Sprintf("%dm", mins)
}

func extractLink(text, prefix string) string {
	for _, l := range strings.Split(text, "\n") {
		if v, ok := strings.CutPrefix(l, prefix); ok {
			return strings.TrimSpace(v)
		}
	}
	return ""
}

// emailStyle is the <style> block: phones get narrower padding, and clients
// that honour prefers-color-scheme get the dark palette. Inline styles carry
// the light look for every other client.
const emailStyle = `body{margin:0;padding:0}
@media (max-width:620px){.wrap{padding:24px 12px!important}.pad{padding-left:24px!important;padding-right:24px!important}}
@media (prefers-color-scheme:dark){
.bg{background:#0a0a0b!important}
.card{background:#111113!important;border-color:#27272a!important}
.ink{color:#fafafa!important}.ink2{color:#a1a1aa!important}.ink3{color:#8a8a93!important}
.line{border-color:#27272a!important}
.soft{background:#18181b!important;border-color:#27272a!important;color:#d4d4d8!important}
.btn{background:#fafafa!important;border-color:#fafafa!important}.btn a{color:#09090b!important}
.btn2{background:#111113!important;border-color:#3f3f46!important}.btn2 a{color:#fafafa!important}
.t-bad{background:#2b1515!important;color:#f87171!important}.d-bad{background:#f87171!important}
.t-warn{background:#2a2110!important;color:#fbbf24!important}.d-warn{background:#fbbf24!important}
.t-ok{background:#10261a!important;color:#4ade80!important}.d-ok{background:#4ade80!important}
.t-info{background:#111f36!important;color:#60a5fa!important}.d-info{background:#60a5fa!important}
}`

var emailTemplate = template.Must(template.New("email").Parse(`<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light dark"><meta name="supported-color-schemes" content="light dark"><title>{{.Title}}</title>
<style>` + emailStyle + `</style></head>
<body class="bg" style="margin:0;padding:0;background:#fafafa;-webkit-text-size-adjust:100%;">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;">{{.Preheader}}&#8199;&#65279;&#847;&#8199;&#65279;&#847;&#8199;&#65279;&#847;</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" class="bg" style="background:#fafafa;">
<tr><td align="center" class="wrap" style="padding:40px 16px;">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="width:100%;max-width:600px;font-family:Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <tr><td style="padding:0 4px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td class="ink" style="font-size:15px;font-weight:600;letter-spacing:-0.01em;color:#18181b;">{{if .Logo}}<img src="{{.Logo}}" width="22" height="22" alt="" style="display:inline-block;width:22px;height:22px;border:0;vertical-align:middle;margin-right:8px;">{{end}}<span style="vertical-align:middle;">Sentinel</span></td>
      {{if .Label}}<td align="right" class="ink3" style="font-size:13px;color:#696971;">{{.Label}}</td>{{end}}
    </tr></table>
  </td></tr>
  <tr><td class="card" style="background:#ffffff;border:1px solid #e4e4e7;border-radius:10px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
      <tr><td class="pad" style="padding:32px 32px 0;">
        {{if .Badge}}<span class="t-{{.Tone.Name}}" style="display:inline-block;background:{{.Tone.Tint}};color:{{.Tone.Fg}};font-size:12px;font-weight:500;line-height:18px;padding:2px 10px 2px 8px;border-radius:999px;"><span class="d-{{.Tone.Name}}" style="display:inline-block;width:6px;height:6px;border-radius:3px;background:{{.Tone.Fg}};vertical-align:middle;margin:-2px 6px 0 0;"></span>{{.Badge}}</span>{{end}}
        <h1 class="ink" style="margin:{{if .Badge}}16px{{else}}0{{end}} 0 0;font-size:20px;line-height:1.35;font-weight:600;letter-spacing:-0.01em;color:#18181b;word-break:break-word;">{{.Summary}}</h1>
        {{if .Lead}}<p class="ink2" style="margin:8px 0 0;font-size:15px;line-height:1.6;color:#52525b;word-break:break-word;">{{.Lead}}</p>{{end}}
      </td></tr>
      {{if .Code}}<tr><td class="pad" style="padding:24px 32px 0;">
        <div class="soft ink" style="padding:18px 16px 18px 25px;background:#fafafa;border:1px solid #e4e4e7;border-radius:8px;text-align:center;font-family:'JetBrains Mono',ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:30px;line-height:1.2;font-weight:600;letter-spacing:0.3em;color:#18181b;">{{.Code}}</div>
      </td></tr>{{end}}
      {{if .Hosts}}<tr><td class="pad" style="padding:24px 32px 0;">
        <p class="ink3" style="margin:0 0 8px;font-size:13px;font-weight:500;color:#696971;">Servers</p>
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" class="soft" style="background:#fafafa;border:1px solid #e4e4e7;border-radius:8px;">
        {{range $i, $h := .Hosts}}<tr><td class="ink line" style="padding:9px 14px;{{if $i}}border-top:1px solid #e4e4e7;{{end}}font-size:14px;line-height:1.5;color:#18181b;word-break:break-word;"><span class="d-{{$.Tone.Name}}" style="display:inline-block;width:6px;height:6px;border-radius:3px;background:{{$.Tone.Fg}};vertical-align:middle;margin:-2px 10px 0 0;"></span>{{$h}}</td></tr>{{end}}
        </table>
      </td></tr>{{end}}
      {{if .Facts}}<tr><td class="pad" style="padding:24px 32px 0;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="font-size:14px;line-height:1.5;">
        {{range .Facts}}<tr>
          <td class="ink3 line" style="padding:10px 16px 10px 0;border-top:1px solid #f0f0f2;color:#696971;width:36%;vertical-align:top;">{{index . 0}}</td>
          <td class="ink line" style="padding:10px 0;border-top:1px solid #f0f0f2;color:#18181b;font-weight:500;vertical-align:top;word-break:break-word;">{{index . 1}}</td>
        </tr>{{end}}
        </table>
      </td></tr>{{end}}
      {{if .Detail}}<tr><td class="pad" style="padding:24px 32px 0;">
        <p class="ink3" style="margin:0 0 8px;font-size:13px;font-weight:500;color:#696971;">Details</p>
        <div class="soft" style="padding:12px 14px;background:#fafafa;border:1px solid #e4e4e7;border-radius:8px;font-family:'JetBrains Mono',ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:13px;line-height:1.6;color:#3f3f46;white-space:pre-wrap;word-break:break-word;">{{.Detail}}</div>
      </td></tr>{{end}}
      {{range .Paragraphs}}<tr><td class="pad" style="padding:16px 32px 0;">
        <p class="ink2" style="margin:0;font-size:15px;line-height:1.6;color:#52525b;white-space:pre-line;word-break:break-word;">{{.}}</p>
      </td></tr>{{end}}
      {{if or .URL .AckURL}}<tr><td class="pad" style="padding:28px 32px 0;">
        <table role="presentation" cellpadding="0" cellspacing="0"><tr>
        {{if .URL}}<td class="btn" style="background:#18181b;border:1px solid #18181b;border-radius:6px;"><a href="{{.URL}}" style="display:inline-block;padding:9px 16px;font-size:14px;font-weight:500;line-height:20px;color:#fafafa;text-decoration:none;">{{.URLLabel}}</a></td>{{end}}
        {{if and .URL .AckURL}}<td style="width:8px;font-size:0;line-height:0;">&nbsp;</td>{{end}}
        {{if .AckURL}}<td class="btn2" style="background:#ffffff;border:1px solid #e4e4e7;border-radius:6px;"><a href="{{.AckURL}}" style="display:inline-block;padding:9px 16px;font-size:14px;font-weight:500;line-height:20px;color:#18181b;text-decoration:none;">Acknowledge</a></td>{{end}}
        </tr></table>
      </td></tr>{{end}}
      <tr><td style="height:32px;font-size:0;line-height:0;">&nbsp;</td></tr>
    </table>
  </td></tr>
  {{if .Footer}}<tr><td class="ink3" style="padding:20px 4px 0;font-size:12px;line-height:1.6;color:#696971;">{{.Footer}}</td></tr>{{end}}
</table>
</td></tr></table>
</body></html>`))
