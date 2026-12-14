//go:build !windows

package main

import (
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestWriteNewKeepsExisting(t *testing.T) {
	p := filepath.Join(t.TempDir(), "logs.conf")
	if !writeNew(p, "a\n", 0o644, "") {
		t.Fatal("first write refused")
	}
	if writeNew(p, "b\n", 0o644, "") {
		t.Fatal("overwrote an existing file")
	}
	if b, _ := os.ReadFile(p); string(b) != "a\n" {
		t.Fatalf("content = %q", b)
	}
}

func TestPluginTypesSeesAnyFileName(t *testing.T) {
	dir := t.TempDir()
	os.WriteFile(filepath.Join(dir, "main-db.conf"), []byte("type = MySQL\ndsn = x\n"), 0o644)
	if have := pluginTypes(dir); !have["mysql"] || have["redis"] {
		t.Fatalf("types = %v", have)
	}
}

func TestNginxConfDirNeedsALiveInclude(t *testing.T) {
	base := t.TempDir()
	os.Mkdir(filepath.Join(base, "conf.d"), 0o755)
	old := nginxBases
	nginxBases = []string{filepath.Join(t.TempDir(), "absent"), base}
	t.Cleanup(func() { nginxBases = old })
	for conf, want := range map[string]bool{
		"http {\n    include " + base + "/conf.d/*.conf;\n}\n":       true,
		"http { include conf.d/*.conf; }\n":                          true, // relative to the config
		"http {\n    include \"conf.d/*.conf\";\n}\n":                true,
		"http {\n    #include " + base + "/conf.d/*.conf;\n}\n":      false,
		"http {\n    # include conf.d/*.conf;\n}\n":                  false,
		"http {\n    include " + base + "/conf.d/default.conf;\n}\n": false,
		"http {\n    include conf.d/*.inc;\n}\n":                     false,
		"http {\n    include sites-enabled/*;\n}\n":                  false, // FreeBSD's sample has none
	} {
		os.WriteFile(filepath.Join(base, "nginx.conf"), []byte(conf), 0o644)
		if got := nginxConfDir() != ""; got != want {
			t.Errorf("%q: included = %v, want %v", conf, got, want)
		}
	}
}

// fakeNginx puts an nginx on PATH that accepts every config and logs its
// arguments, and a config that includes conf.d.
func fakeNginx(t *testing.T) (confd, log string) {
	bin, base := t.TempDir(), t.TempDir()
	log = filepath.Join(bin, "calls")
	os.WriteFile(filepath.Join(bin, "nginx"), []byte("#!/bin/sh\necho \"$*\" >>"+log+"\n"), 0o755)
	t.Setenv("PATH", bin+":/usr/bin:/bin")
	confd = filepath.Join(base, "conf.d")
	os.Mkdir(confd, 0o755)
	os.WriteFile(filepath.Join(base, "nginx.conf"), []byte("http { include conf.d/*.conf; }\n"), 0o644)
	oldBases, oldAddr, oldWait := nginxBases, nginxStatusAddr, nginxReloadWait
	nginxBases, nginxReloadWait = []string{base}, 10*time.Millisecond
	t.Cleanup(func() { nginxBases, nginxStatusAddr, nginxReloadWait = oldBases, oldAddr, oldWait })
	return confd, log
}

// nginx -t doesn't bind ports: a status page on a taken port would pass it
// and then keep nginx from starting at the next boot.
func TestNginxStatusSkipsATakenPort(t *testing.T) {
	confd, _ := fakeNginx(t)
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	go func() { // another program's port: it answers, but not as nginx
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			c.Close()
		}
	}()
	nginxStatusAddr = ln.Addr().String()
	if url := nginxStatus(); url != "" {
		t.Fatalf("url = %q", url)
	}
	if exists(filepath.Join(confd, "sentinel-status.conf")) {
		t.Fatal("wrote a status page on a taken port")
	}
}

// A status page nginx accepted but doesn't serve is taken out again.
func TestNginxStatusRemovesAPageThatDoesNotAnswer(t *testing.T) {
	confd, log := fakeNginx(t)
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	nginxStatusAddr = ln.Addr().String()
	ln.Close() // free, but nothing will answer there
	if url := nginxStatus(); url != "" {
		t.Fatalf("url = %q", url)
	}
	if exists(filepath.Join(confd, "sentinel-status.conf")) {
		t.Fatal("left a status page that doesn't answer")
	}
	if b, _ := os.ReadFile(log); strings.Count(string(b), "-s reload") != 2 {
		t.Fatalf("nginx calls:\n%s", b)
	}
}

func TestPostgresSocket(t *testing.T) {
	a, b := t.TempDir(), t.TempDir()
	old := pgSocketDirs
	pgSocketDirs = []string{a, b}
	t.Cleanup(func() { pgSocketDirs = old })
	touch := func(p string) { os.WriteFile(p, nil, 0o644) }
	if d, _ := postgresSocket(); d != "" {
		t.Fatalf("found %q with no server", d)
	}
	// Debian's second cluster, with nothing on the default port.
	touch(filepath.Join(a, ".s.PGSQL.5433.lock"))
	touch(filepath.Join(a, ".s.PGSQL.5433"))
	if d, p := postgresSocket(); d != a || p != "5433" {
		t.Fatalf("got %q %q", d, p)
	}
	// The default port wins, in any of the directories (FreeBSD: /tmp).
	touch(filepath.Join(b, ".s.PGSQL.5432"))
	if d, p := postgresSocket(); d != b || p != "5432" {
		t.Fatalf("got %q %q", d, p)
	}
}

func TestNginxRunningNeedsALiveMaster(t *testing.T) {
	dir := t.TempDir()
	pidFile := filepath.Join(dir, "nginx.pid")
	old := nginxPidPaths
	t.Cleanup(func() { nginxPidPaths = old })
	nginxPidPaths = []string{pidFile}

	if nginxRunning() {
		t.Fatal("no pid file: not running")
	}
	// A process that has exited: installed, stopped, stale pid file.
	cmd := exec.Command("true")
	if err := cmd.Run(); err != nil {
		t.Skip("no true binary:", err)
	}
	os.WriteFile(pidFile, []byte(strconv.Itoa(cmd.Process.Pid)+"\n"), 0o644)
	if nginxRunning() {
		t.Fatal("a stale pid file must not count as running")
	}
	os.WriteFile(pidFile, []byte(strconv.Itoa(os.Getpid())+"\n"), 0o644)
	if !nginxRunning() {
		t.Fatal("a live process must count as running")
	}
	os.WriteFile(pidFile, []byte("garbage"), 0o644)
	if nginxRunning() {
		t.Fatal("an unreadable pid must not count")
	}
}

func TestUndoRemovesOnlyFilesAutoconfigStillOwns(t *testing.T) {
	dir := t.TempDir()
	mine := filepath.Join(dir, "nginx", "sentinel-status.conf")
	theirs := filepath.Join(dir, "httpd", "sentinel-status.conf")
	recorded := filepath.Join(dir, "other", "sentinel-status.conf")
	for _, p := range []string{mine, theirs, recorded} {
		os.MkdirAll(filepath.Dir(p), 0o755)
	}
	os.WriteFile(mine, []byte(autoconfigNote+"\nserver {}\n"), 0o644)
	// Edited by a person, who deleted the note as it asks: theirs now.
	os.WriteFile(theirs, []byte("<Location /server-status>\n</Location>\n"), 0o644)
	os.WriteFile(recorded, []byte(autoconfigNote+"\n"), 0o644)
	os.WriteFile(filepath.Join(dir, autoconfigMade), []byte("file "+recorded+"\n"), 0o600)

	old := statusPageFiles
	t.Cleanup(func() { statusPageFiles = old })
	statusPageFiles = []string{mine, theirs}

	undoAutoconfig(dir)
	if exists(mine) || exists(recorded) {
		t.Fatal("files autoconfig wrote should be gone")
	}
	if !exists(theirs) {
		t.Fatal("a file a person took over must stay")
	}
	if exists(filepath.Join(dir, autoconfigMade)) {
		t.Fatal("the record should go with what it listed")
	}
}

func TestRecordMadeAppends(t *testing.T) {
	dir := t.TempDir()
	made = []string{"file /a"}
	recordMade(dir)
	made = []string{"postgres-role sentinel"}
	recordMade(dir)
	b, _ := os.ReadFile(filepath.Join(dir, autoconfigMade))
	if string(b) != "file /a\npostgres-role sentinel\n" || made != nil {
		t.Fatalf("record = %q, made = %v", b, made)
	}
}
