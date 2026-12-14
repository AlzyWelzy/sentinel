//go:build !windows

package main

import (
	"strings"
	"testing"
)

// Cron gives a minimal PATH; the restart tools must still be found.
func TestFindToolWithoutSbinInPath(t *testing.T) {
	t.Setenv("PATH", "/nonexistent")
	if _, ok := findTool("sh"); !ok {
		t.Fatal("expected to find sh in the standard directories")
	}
	if _, ok := findTool("definitely-not-a-real-tool"); ok {
		t.Fatal("found a tool that doesn't exist")
	}
}

// FreeBSD's service(8) and cron give only /sbin:/bin:/usr/sbin:/usr/bin;
// sudo, psql and mysql live in /usr/local/bin there (NetBSD: /usr/pkg/bin).
func TestWithSystemDirs(t *testing.T) {
	got := withSystemDirs("/sbin:/bin:/usr/sbin:/usr/bin")
	want := "/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin:/usr/pkg/sbin:/usr/pkg/bin"
	if got != want {
		t.Fatalf("got %q", got)
	}
	if got := withSystemDirs(want); got != want {
		t.Fatalf("not idempotent: %q", got)
	}
	if got := withSystemDirs("/opt/x/bin:"); !strings.HasPrefix(got, "/opt/x/bin:/usr/local/sbin") || strings.Contains(got, "::") {
		t.Fatalf("the user's PATH comes first, empty entries dropped: %q", got)
	}
}
