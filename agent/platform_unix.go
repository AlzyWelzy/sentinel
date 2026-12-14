//go:build !windows

package main

import (
	"context"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
)

const exeSuffix = ""

func defaultStateDir() string { return "/var/lib/sentinel" }

// runAsService reports false: on Unix the init system (systemd, OpenRC,
// rc.d) runs `sentinel-agent run` as a normal foreground process.
func runAsService(func(context.Context)) (bool, error) { return false, nil }

// replaceExecutable swaps in the new binary. rename(2) is atomic and works on
// a running executable: the old inode stays alive until the process exits.
func replaceExecutable(newPath, target string) error { return os.Rename(newPath, target) }

// restartService restarts the agent with whichever init system is present.
// FreeBSD, NetBSD and OpenBSD name the service with an underscore because
// rc.subr variables can't contain dashes.
func restartService(name string) error {
	try := [][]string{
		{"systemctl", "restart", name},
		{"rc-service", name, "restart"},          // OpenRC (Alpine)
		{"rcctl", "restart", underscore(name)},   // OpenBSD
		{"service", underscore(name), "restart"}, // FreeBSD, NetBSD
	}
	for _, cmd := range try {
		if path, ok := findTool(cmd[0]); ok {
			return exec.Command(path, cmd[1:]...).Run()
		}
	}
	return errors.New("no supported init system found to restart " + name)
}

// systemDirs hold what the agent runs (sudo, psql, nginx, smartctl), and
// the BSDs keep packages outside the base system: /usr/local on FreeBSD and
// OpenBSD, /usr/pkg on NetBSD.
var systemDirs = []string{"/usr/local/sbin", "/usr/local/bin", "/usr/pkg/sbin", "/usr/pkg/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin"}

// withSystemDirs appends the systemDirs that path lacks. FreeBSD's service(8)
// (/sbin:/bin:/usr/sbin:/usr/bin) and cron start the agent and its hourly
// update without /usr/local, where sudo, psql and mysql are.
func withSystemDirs(path string) string {
	have := filepath.SplitList(path)
	out := slices.DeleteFunc(slices.Clone(have), func(d string) bool { return d == "" })
	for _, d := range systemDirs {
		if !slices.Contains(have, d) {
			out = append(out, d)
		}
	}
	return strings.Join(out, string(os.PathListSeparator))
}

func setSystemPath() { os.Setenv("PATH", withSystemDirs(os.Getenv("PATH"))) }

// findTool looks in PATH and then the usual sbin directories: cron and
// non-interactive root shells (NetBSD in particular) often leave those out.
func findTool(name string) (string, bool) {
	if path, err := exec.LookPath(name); err == nil {
		return path, true
	}
	for _, dir := range systemDirs {
		path := filepath.Join(dir, name)
		if info, err := os.Stat(path); err == nil && !info.IsDir() && info.Mode()&0o111 != 0 {
			return path, true
		}
	}
	return "", false
}

func underscore(name string) string {
	b := []byte(name)
	for i, c := range b {
		if c == '-' {
			b[i] = '_'
		}
	}
	return string(b)
}

func defaultConfigDir() string { return "/etc/sentinel" }

func defaultServiceUser() string {
	if runtime.GOOS == "openbsd" {
		return "_sentinel"
	}
	return "sentinel"
}

// privileged: root, as the update job runs.
func privileged() bool { return os.Geteuid() == 0 }
