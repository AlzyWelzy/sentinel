//go:build !windows

package main

import (
	"os"
	"path/filepath"
	"testing"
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
