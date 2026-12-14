//go:build !windows

package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"net"
	"os"
	"os/exec"
	"os/user"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/AlzyWelzy/sentinel/agent/plugins"
)

// autoconfigRev is bumped when autoconfig learns something new, so servers
// that already ran an older revision run it again on their next update.
const (
	autoconfigRev    = "5"
	autoconfigMarker = ".autoconfig" // in the config dir: the revision, or "off"
	autoconfigNote   = "# Written by sentinel-agent autoconfig. Delete this line before editing, or updates may refresh the file."
)

// cmdAutoconfig: sentinel-agent autoconfig [--no-logs] [--off]. Run as root.
// Finds what runs on this server (journal and log files, Redis, nginx,
// Apache, Docker, PostgreSQL, MySQL/MariaDB, SMART/IPMI) and writes the
// config for each. Files that already exist are left alone.
func cmdAutoconfig(args []string) error {
	fs := flag.NewFlagSet("autoconfig", flag.ExitOnError)
	configDir := fs.String("config-dir", defaultConfigDir(), "agent config directory")
	svcUser := fs.String("user", defaultServiceUser(), "the agent's user")
	noLogs := fs.Bool("no-logs", false, "don't ship any logs")
	off := fs.Bool("off", false, "never autoconfigure this server (updates included)")
	ifDue := fs.Bool("if-due", false, "only if this revision hasn't run and the server isn't opted out (used by update)")
	undo := fs.Bool("undo", false, "remove what autoconfig set up outside the agent (status pages, database logins); used by uninstall")
	fs.Parse(args)
	if *ifDue {
		maybeAutoconfigure()
		return nil
	}
	if os.Geteuid() != 0 {
		return errors.New("run as root: sudo sentinel-agent autoconfig")
	}
	if *undo {
		undoAutoconfig(*configDir)
		return nil
	}
	marker := filepath.Join(*configDir, autoconfigMarker)
	if *off {
		return os.WriteFile(marker, []byte("off\n"), 0o644)
	}
	if !autoconfigure(*configDir, *svcUser, *noLogs) {
		fmt.Println("Nothing new to set up.")
	}
	return os.WriteFile(marker, []byte(autoconfigRev+"\n"), 0o644)
}

// maybeAutoconfigure runs from the (root) update job, so servers installed
// before autoconfig existed get it once without anyone logging in. It reports
// whether anything was written, i.e. whether the agent should restart.
func maybeAutoconfigure() bool {
	if os.Geteuid() != 0 {
		return false
	}
	dir := defaultConfigDir()
	marker := filepath.Join(dir, autoconfigMarker)
	b, _ := os.ReadFile(marker)
	m := strings.TrimSpace(string(b))
	if m == "off" {
		return false
	}
	if m == autoconfigRev {
		// Already ran. Every hour: pick up services installed since, keep
		// logs.conf current (Docker installed later) and hardware runnable.
		changed := false
		note := func(ok bool, what string) {
			if ok {
				changed = true
				fmt.Println("autoconfig: " + what)
			}
		}
		lc := filepath.Join(dir, "logs.conf")
		note(refreshLogsConf(lc), "log shipping updated")
		detectServices(dir, defaultServiceUser(), note)
		return repairHardware(dir, defaultServiceUser()) || changed
	}
	changed := autoconfigure(dir, defaultServiceUser(), false)
	os.WriteFile(marker, []byte(autoconfigRev+"\n"), 0o644)
	return changed
}

// repairHardware re-runs enable-hardware when the SMART/IPMI plugins it wrote
// can't run: sudo missing (an earlier install failed, or it was removed), or
// the sudoers rule no longer matches the plugin files (disks replaced or
// added, rule edited). Without this, sudo refuses every collection and mails
// root about it. Cheap when all is well: it only reads files.
func repairHardware(dir, svcUser string) bool {
	pdir := filepath.Join(dir, "plugins.d")
	// LVM storage arrived after hardware monitoring: set it up once where
	// there's LVM to report and no lvm.conf yet.
	lvmNew := false
	if vgs, lvs, ok := lvmTools(); ok && !fileExists(filepath.Join(pdir, "lvm.conf")) && !tried(dir, "lvm") {
		markTried(dir, "lvm")
		lvmNew = lvmHasStorage(vgs, lvs)
	}
	want := hardwareCommands(pdir)
	if want == nil && !lvmNew {
		return false
	}
	ok := !lvmNew
	if has("sudo") {
		rules, _ := os.ReadFile(hardwareSudoers())
		for _, c := range want {
			if !strings.Contains(string(rules), sudoersEscape(strings.Join(c, " "))) {
				ok = false
			}
		}
	} else if !hardwareTimerCurrent(dir) {
		ok = false // neither sudo nor an up-to-date root timer
	}
	if ok {
		// Rules match; a SMART list whose disks all fail (one was pulled or
		// renumbered) still needs a rescan.
		smart := filepath.Join(pdir, "smart.conf")
		ipmi := filepath.Join(pdir, "ipmi.conf")
		smartBad := fileExists(smart) && probePlugin(smart) != nil
		ipmiBad := false
		if fileExists(ipmi) {
			err := probePlugin(ipmi)
			ipmiBad = err != nil && strings.Contains(err.Error(), "no sensor readings")
		}
		if !smartBad && !ipmiBad {
			return false
		}
	}
	before := hardwareFiles(pdir)
	if !has("sudo") {
		installPackages([]string{"sudo"}) // else enable-hardware falls back to the root timer
	}
	if err := cmdEnableHardware([]string{"--config-dir", dir, "--user", svcUser}); err != nil {
		fmt.Println("autoconfig: hardware monitoring:", err)
	}
	// Restart the agent only when something actually changed.
	return hardwareFiles(pdir) != before
}

// hardwareFiles is the content of everything enable-hardware writes.
func hardwareFiles(pdir string) string {
	var b strings.Builder
	for _, p := range []string{filepath.Join(pdir, "smart.conf"), filepath.Join(pdir, "ipmi.conf"), filepath.Join(pdir, "lvm.conf"), hardwareSudoers(), dropInFile, hardwareTimerFile, hardwareServiceFile} {
		c, _ := os.ReadFile(p)
		b.WriteString(p + "\x00" + string(c) + "\x00")
	}
	return b.String()
}

func autoconfigure(dir, svcUser string, noLogs bool) bool {
	pdir := filepath.Join(dir, "plugins.d")
	if err := os.MkdirAll(pdir, 0o755); err != nil {
		fmt.Println("autoconfig:", err)
		return false
	}
	changed := false
	note := func(ok bool, what string) {
		if ok {
			changed = true
			fmt.Println("autoconfig: " + what)
		}
	}
	if !noLogs {
		lc := filepath.Join(dir, "logs.conf")
		what := "/var/log"
		if strings.Contains(logsConf(), "journal = true") {
			what = "the journal and /var/log"
		}
		note(writeNew(lc, logsConf(), 0o644, "") || refreshLogsConf(lc), "log shipping on: "+what)
	}
	if portFree("127.0.0.1:4318") {
		note(writeNew(filepath.Join(dir, "apm.conf"), autoconfigNote+"\nlisten = 127.0.0.1:4318\n", 0o644, ""), "APM receiver on 127.0.0.1:4318")
	}

	have := detectServices(dir, svcUser, note)

	// Rev 3 wrote hardware plugins on servers without the sudo binary
	// (Proxmox ships none, though /etc/sudoers.d can exist), where they can
	// never run; redo those.
	if (!have["smart"] && !have["ipmi"]) || !has("sudo") {
		if physical() {
			installHardwareTools()
		}
		_, s := findTool("smartctl")
		_, i := findTool("ipmitool")
		if (s || i) && !has("sudo") {
			installPackages([]string{"sudo"})
		}
		if (s || i) && cmdEnableHardware([]string{"--config-dir", dir, "--user", svcUser}) == nil {
			changed = true
		}
	}
	// A BMC device that returns no sensor readings would alert forever; drop
	// the IPMI plugin we wrote there.
	ipmi := filepath.Join(pdir, "ipmi.conf")
	if b, err := os.ReadFile(ipmi); err == nil && strings.Contains(string(b), "Written by sentinel-agent enable-hardware") {
		if err := probePlugin(ipmi); err != nil && strings.Contains(err.Error(), "no sensor readings") {
			os.Remove(ipmi)
			note(true, "IPMI off: the BMC returns no sensor readings")
		}
	}
	return changed
}

// logsConf ships the journal (where there is one) and every text log under
// /var/log; the agent skips rotated copies, binary files and, with the
// journal on, rsyslog's copies of it.
func logsConf() string {
	var b strings.Builder
	b.WriteString(autoconfigNote + "\n# Comment every line out to stop shipping.\n")
	if _, ok := findTool("journalctl"); ok && exists("/run/systemd/system") {
		b.WriteString("journal = true\n")
	}
	b.WriteString("dir = /var/log\n")
	if firstExisting("/var/run/docker.sock", "/run/docker.sock") != "" {
		b.WriteString("docker = true\n")
	}
	return b.String()
}

// refreshLogsConf rewrites a logs.conf that autoconfig wrote and nobody
// edited (its first line is still our note), so new revisions reach it.
func refreshLogsConf(path string) bool {
	b, err := os.ReadFile(path)
	ours := strings.HasPrefix(string(b), autoconfigNote+"\n") ||
		strings.HasPrefix(string(b), "# Written by sentinel-agent autoconfig. Edit freely; it is never overwritten.\n") // rev 1
	if err != nil || !ours {
		return false
	}
	want := logsConf()
	if string(b) == want {
		return false
	}
	return os.WriteFile(path, []byte(want), 0o644) == nil
}

// nginxRunning: a live master process is named in nginx's pid file (the
// configured --pid-path, or a usual place).
func nginxRunning() bool {
	paths := append([]string(nil), nginxPidPaths...)
	if nginx, ok := findTool("nginx"); ok {
		out, _ := exec.Command(nginx, "-V").CombinedOutput() // prints to stderr
		for _, f := range strings.Fields(string(out)) {
			if p, ok := strings.CutPrefix(f, "--pid-path="); ok {
				paths = append([]string{p}, paths...)
			}
		}
	}
	for _, p := range paths {
		b, err := os.ReadFile(p)
		if err != nil {
			continue
		}
		pid, err := strconv.Atoi(strings.TrimSpace(string(b)))
		if err != nil || pid <= 1 {
			continue
		}
		if err := syscall.Kill(pid, 0); err == nil || errors.Is(err, syscall.EPERM) {
			return true
		}
	}
	return false
}

// nginxStatus finds a stub_status page, adding a local-only one if nginx
// has none. A config nginx rejects, or one whose page then doesn't answer,
// is removed again.
func nginxStatus() string {
	nginx, ok := findTool("nginx")
	if !ok {
		return ""
	}
	url := "http://" + nginxStatusAddr + "/stub_status" // ours, once added
	for _, u := range []string{"http://127.0.0.1/nginx_status", "http://127.0.0.1/stub_status", url} {
		if httpOK(u) {
			return u
		}
	}
	conf := nginxConfDir()
	if conf == "" {
		fmt.Println("autoconfig: nginx found, but it has no stub_status page and no conf.d directory its config includes: add one (see the guide)")
		return ""
	}
	conf = filepath.Join(conf, "sentinel-status.conf")
	if exists(conf) {
		return ""
	}
	// nginx -t doesn't bind its ports: a taken one would pass the test, fail
	// the reload quietly, and stop nginx from starting at the next boot.
	if !portFree(nginxStatusAddr) {
		fmt.Println("autoconfig: nginx found, but it has no stub_status page and " + nginxStatusAddr + " for one is taken: add one (see the guide)")
		return ""
	}
	body := autoconfigNote + "\n# Local-only status page for the Sentinel agent.\n" +
		"server {\n    listen " + nginxStatusAddr + ";\n    access_log off;\n    location = /stub_status { stub_status; }\n}\n"
	if os.WriteFile(conf, []byte(body), 0o644) != nil {
		return ""
	}
	made = append(made, "file "+conf)
	if exec.Command(nginx, "-t").Run() != nil || exec.Command(nginx, "-s", "reload").Run() != nil {
		os.Remove(conf)
		return ""
	}
	for range 5 {
		time.Sleep(nginxReloadWait)
		if httpOK(url) {
			return url
		}
	}
	os.Remove(conf)
	exec.Command(nginx, "-s", "reload").Run()
	fmt.Println("autoconfig: nginx didn't serve the status page it was given; removed it again")
	return ""
}

var (
	nginxPidPaths   = []string{"/run/nginx.pid", "/var/run/nginx.pid", "/var/run/nginx/nginx.pid", "/usr/local/var/run/nginx.pid"}
	nginxStatusAddr = "127.0.0.1:8899"
	nginxReloadWait = time.Second
	// nginxBases hold nginx.conf: /etc/nginx on Linux and OpenBSD,
	// /usr/local/etc/nginx on FreeBSD, /usr/pkg/etc/nginx on NetBSD.
	nginxBases = []string{"/etc/nginx", "/usr/local/etc/nginx", "/usr/pkg/etc/nginx"}
)

// nginxConfDir is a conf.d directory whose *.conf files the main nginx
// config includes; a commented-out include, or one of a single file or of
// other names, doesn't count.
func nginxConfDir() string {
	for _, base := range nginxBases {
		main, err := os.ReadFile(filepath.Join(base, "nginx.conf"))
		confd := filepath.Join(base, "conf.d")
		if err != nil || !exists(confd) {
			continue
		}
		for _, inc := range nginxIncludes(string(main)) {
			if !filepath.IsAbs(inc) {
				inc = filepath.Join(base, inc) // relative to the config's own directory
			}
			if ok, _ := filepath.Match(inc, filepath.Join(confd, "sentinel-status.conf")); ok {
				return confd
			}
		}
	}
	return ""
}

// nginxIncludes lists what an nginx config's include directives name.
func nginxIncludes(conf string) []string {
	var out []string
	for _, line := range strings.Split(conf, "\n") {
		if i := strings.IndexByte(line, '#'); i >= 0 {
			line = line[:i]
		}
		for _, stmt := range strings.FieldsFunc(line, func(r rune) bool { return r == ';' || r == '{' || r == '}' }) {
			if f := strings.Fields(stmt); len(f) == 2 && f[0] == "include" {
				out = append(out, strings.Trim(f[1], `"'`))
			}
		}
	}
	return out
}

// pgSocketDirs hold the server's socket: /var/run/postgresql on Debian and
// RHEL (which also uses /tmp), /tmp on the BSDs.
var pgSocketDirs = []string{"/var/run/postgresql", "/run/postgresql", "/tmp"}

// postgresSocket finds a local PostgreSQL server by its socket, preferring
// the default port; with several clusters, the others aren't monitored.
func postgresSocket() (dir, port string) {
	for _, d := range pgSocketDirs {
		if exists(filepath.Join(d, ".s.PGSQL.5432")) {
			return d, "5432"
		}
	}
	for _, d := range pgSocketDirs {
		socks, _ := filepath.Glob(filepath.Join(d, ".s.PGSQL.*"))
		for _, s := range socks {
			p := strings.TrimPrefix(filepath.Base(s), ".s.PGSQL.")
			if _, err := strconv.ParseUint(p, 10, 16); err == nil { // not the .lock files
				return d, p
			}
		}
	}
	return "", ""
}

// runAs runs a command as u, in its own session so that nothing can prompt
// on the installer's terminal, for at most 30 seconds.
func runAs(u *user.User, env []string, stdin string, name string, args ...string) ([]byte, error) {
	uid, uerr := strconv.ParseUint(u.Uid, 10, 32)
	gid, gerr := strconv.ParseUint(u.Gid, 10, 32)
	if uerr != nil || gerr != nil {
		return nil, fmt.Errorf("user %s has no numeric ids", u.Username)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, name, args...)
	cmd.SysProcAttr = &syscall.SysProcAttr{Setsid: true, Credential: &syscall.Credential{Uid: uint32(uid), Gid: uint32(gid)}}
	cmd.Env = env
	cmd.Dir = "/"
	if stdin != "" {
		cmd.Stdin = strings.NewReader(stdin)
	}
	return cmd.CombinedOutput()
}

// setupPostgres gives the agent's OS user a login role with pg_monitor; it
// connects over the local socket with peer auth, so no password is stored.
func setupPostgres(svcUser string) string {
	psql, ok := findTool("psql")
	if !ok {
		return ""
	}
	dir, port := postgresSocket()
	if dir == "" {
		return ""
	}
	// The server's own OS user owns its socket: postgres on Linux and
	// FreeBSD, _postgresql on OpenBSD, pgsql on NetBSD.
	owner, err := fileOwner(filepath.Join(dir, ".s.PGSQL."+port))
	if err != nil {
		return ""
	}
	sql := fmt.Sprintf(`DO $$BEGIN IF current_setting('server_version_num')::int < 100000 THEN RAISE EXCEPTION 'PostgreSQL %% is too old to monitor (10 or newer)', current_setting('server_version'); END IF; END$$;
DO $$BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '%[1]s') THEN CREATE ROLE "%[1]s" LOGIN; END IF; END$$;
GRANT pg_monitor TO "%[1]s";
`, svcUser)
	// psql runs as the server's user itself (peer auth), not through su: its
	// options differ between Linux and the BSDs, and that user may have no
	// shell. -w: where the server wants a password, fail rather than ask.
	env := []string{"PATH=/usr/local/bin:/usr/pkg/bin:/usr/bin:/bin", "HOME=/", "PGHOST=" + dir, "PGPORT=" + port}
	had, _ := runAs(owner, env, "", psql, "-X", "-qtA", "-w", "-d", "postgres", "-c", fmt.Sprintf("SELECT 1 FROM pg_roles WHERE rolname = '%s'", svcUser))
	if out, err := runAs(owner, env, sql, psql, "-X", "-q", "-w", "-v", "ON_ERROR_STOP=1", "-d", "postgres"); err != nil {
		fmt.Printf("autoconfig: postgres found but the role couldn't be created: %s\n", firstLine(out, err))
		return ""
	}
	if strings.TrimSpace(string(had)) != "1" {
		made = append(made, "postgres-role "+svcUser) // ours to drop on uninstall
	}
	// The plugin logs in as the agent's user: check that pg_hba.conf lets it.
	if svc, err := user.Lookup(svcUser); err == nil {
		if out, err := runAs(svc, env, "", psql, "-X", "-q", "-w", "-d", "postgres", "-c", "SELECT 1"); err != nil {
			fmt.Printf("autoconfig: postgres role %s made, but it can't log in over the local socket (%s): allow it in pg_hba.conf, e.g. \"local postgres %s peer\"\n", svcUser, firstLine(out, err), svcUser)
			return ""
		}
	}
	dsn := fmt.Sprintf("host=%s user=%s dbname=postgres", dir, svcUser)
	if port != "5432" {
		dsn += " port=" + port
	}
	return dsn
}

// fileOwner is the user that owns path.
func fileOwner(path string) (*user.User, error) {
	info, err := os.Stat(path)
	if err != nil {
		return nil, err
	}
	st, ok := info.Sys().(*syscall.Stat_t)
	if !ok {
		return nil, errors.New("no owner")
	}
	return user.LookupId(strconv.FormatUint(uint64(st.Uid), 10))
}

// firstLine is a command's first line of output, or its error.
func firstLine(out []byte, err error) string {
	if s := strings.TrimSpace(string(out)); s != "" {
		return strings.SplitN(s, "\n", 2)[0]
	}
	return err.Error()
}

// setupMySQL creates a 'sentinel'@'localhost' user with a random password
// (stored 0640 for the agent's group), using root's local socket login.
func setupMySQL(svcUser string) string {
	client, ok := findTool("mysql")
	if !ok {
		if client, ok = findTool("mariadb"); !ok {
			return ""
		}
	}
	sock := mysqlSocket()
	if sock == "" {
		return ""
	}
	buf := make([]byte, 16)
	rand.Read(buf)
	pw := hex.EncodeToString(buf)
	sql := fmt.Sprintf(`CREATE USER IF NOT EXISTS 'sentinel'@'localhost' IDENTIFIED BY '%[1]s';
ALTER USER 'sentinel'@'localhost' IDENTIFIED BY '%[1]s';
GRANT PROCESS, REPLICATION CLIENT ON *.* TO 'sentinel'@'localhost';
`, pw)
	logins := mysqlLogins(sock)
	login, had, last := mysqlLogin(client, logins)
	if login == nil {
		fmt.Printf("autoconfig: MySQL found but neither root nor debian.cnf could log in: %s\n", strings.TrimSpace(string(last)))
		return ""
	}
	if had {
		// Someone's own user: setting our password would break what uses it.
		fmt.Println("autoconfig: MySQL found, but a user 'sentinel'@'localhost' exists already and isn't the agent's: left alone (see the guide to point the plugin at a user)")
		return ""
	}
	cmd := exec.Command(client, login...)
	cmd.Stdin = strings.NewReader(sql)
	if out, err := cmd.CombinedOutput(); err != nil {
		fmt.Printf("autoconfig: MySQL found but the user couldn't be created: %s\n", firstLine(out, err))
		return ""
	}
	made = append(made, "mysql-user sentinel@localhost") // ours to drop on uninstall
	return fmt.Sprintf("sentinel:%s@unix(%s)/", pw, sock)
}

// mysqlSocket is a local MySQL or MariaDB server's socket: Debian, RHEL,
// then the BSDs.
func mysqlSocket() string {
	return firstExisting("/run/mysqld/mysqld.sock", "/var/run/mysqld/mysqld.sock", "/var/lib/mysql/mysql.sock", "/tmp/mysql.sock")
}

func probePlugin(path string) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	settings, err := plugins.ParseKV(f)
	f.Close()
	if err != nil {
		return err
	}
	c := plugins.Config{Name: "probe", Type: settings["type"], Settings: settings, Path: path}
	r := plugins.Collect(context.Background(), []plugins.Config{c})
	if !r[0].Status.OK {
		return errors.New(r[0].Status.Error)
	}
	return nil
}

// pluginTypes lists the types already configured, so a plugin the owner set
// up under any file name is never doubled.
func pluginTypes(dir string) map[string]bool {
	have := map[string]bool{}
	files, _ := filepath.Glob(filepath.Join(dir, "*.conf"))
	for _, p := range files {
		f, err := os.Open(p)
		if err != nil {
			continue
		}
		if s, err := plugins.ParseKV(f); err == nil {
			have[strings.ToLower(s["type"])] = true
		}
		f.Close()
	}
	return have
}

// writeNew creates path only if it doesn't exist, root-owned (group, if set,
// may read it). It reports whether it wrote.
func writeNew(path, body string, mode os.FileMode, group string) bool {
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, mode)
	if err != nil {
		return false
	}
	_, err = f.WriteString(body)
	f.Close()
	if err != nil {
		os.Remove(path)
		return false
	}
	gid := 0
	if group != "" {
		if g, err := user.LookupGroup(group); err == nil {
			gid, _ = strconv.Atoi(g.Gid)
		} else if u, err := user.Lookup(group); err == nil {
			gid, _ = strconv.Atoi(u.Gid)
		}
	}
	os.Chown(path, 0, gid)
	os.Chmod(path, mode)
	return true
}

func addToGroup(u, g string) {
	if p, ok := findTool("usermod"); ok {
		exec.Command(p, "-aG", g, u).Run()
	} else if p, ok := findTool("adduser"); ok {
		exec.Command(p, u, g).Run()
	} else if p, ok := findTool("pw"); ok {
		exec.Command(p, "groupmod", g, "-m", u).Run()
	}
}

// redisSettings reads the port and requirepass from redis.conf, if any.
func redisSettings() (addr, password string) {
	port := "6379"
	for _, p := range []string{"/etc/redis/redis.conf", "/etc/redis.conf", "/etc/redis/6379.conf", "/usr/local/etc/redis.conf", "/usr/pkg/etc/redis.conf"} {
		b, err := os.ReadFile(p)
		if err != nil {
			continue
		}
		for _, line := range strings.Split(string(b), "\n") {
			f := strings.Fields(line)
			if len(f) < 2 || strings.HasPrefix(f[0], "#") {
				continue
			}
			switch f[0] {
			case "port":
				if f[1] != "0" {
					port = f[1]
				}
			case "requirepass":
				password = strings.Trim(f[1], `"'`)
			}
		}
		break
	}
	return "127.0.0.1:" + port, password
}

// apacheStatus makes sure Apache serves /server-status to localhost only,
// turning mod_status on if needed. A config Apache rejects is undone.
func apacheStatus() bool {
	const url = "http://127.0.0.1/server-status?auto"
	if probePluginSettings(map[string]string{"type": "apache", "url": url}) == nil {
		return true
	}
	ctl, ok := findTool("apachectl")
	if !ok {
		if ctl, ok = findTool("apache2ctl"); !ok {
			return false
		}
	}
	var undo func()
	switch {
	case exists("/etc/apache2/mods-available/status.load"):
		// Debian's status.conf already limits it to local requests.
		if exists("/etc/apache2/mods-enabled/status.load") {
			return false
		}
		a2en, ok := findTool("a2enmod")
		if !ok || exec.Command(a2en, "-q", "status").Run() != nil {
			return false
		}
		made = append(made, "apache-mod status")
		undo = func() {
			if a2dis, ok := findTool("a2dismod"); ok {
				exec.Command(a2dis, "-q", "status").Run()
			}
		}
	case exists("/etc/httpd/conf.d"):
		conf := "/etc/httpd/conf.d/sentinel-status.conf"
		if exists(conf) {
			return false
		}
		body := autoconfigNote + "\n# Local-only status page for the Sentinel agent.\n<Location \"/server-status\">\n    SetHandler server-status\n    Require local\n</Location>\n"
		if os.WriteFile(conf, []byte(body), 0o644) != nil {
			return false
		}
		made = append(made, "file "+conf)
		undo = func() { os.Remove(conf) }
	default:
		return false
	}
	if exec.Command(ctl, "configtest").Run() != nil || exec.Command(ctl, "graceful").Run() != nil {
		undo()
		return false
	}
	time.Sleep(2 * time.Second)
	return probePluginSettings(map[string]string{"type": "apache", "url": url}) == nil
}

// physical reports a bare-metal server; SMART and IPMI mean nothing in a VM.
func physical() bool {
	if p, ok := findTool("systemd-detect-virt"); ok {
		out, _ := exec.Command(p).Output()
		return strings.TrimSpace(string(out)) == "none"
	}
	b, _ := os.ReadFile("/sys/class/dmi/id/sys_vendor")
	v := strings.ToLower(string(b))
	for _, vm := range []string{"qemu", "vmware", "xen", "microsoft", "innotek", "bochs", "amazon", "google", "digitalocean", "hetzner", "openstack"} {
		if strings.Contains(v, vm) {
			return false
		}
	}
	return len(v) > 0
}

// installHardwareTools installs smartmontools, and ipmitool where there's a
// BMC, with the system's package manager.
func installHardwareTools() {
	_, haveSmart := findTool("smartctl")
	_, haveIPMI := findTool("ipmitool")
	if !haveIPMI {
		if p, ok := findTool("modprobe"); ok {
			exec.Command(p, "ipmi_devintf").Run()
			exec.Command(p, "ipmi_si").Run()
		}
	}
	var pkgs []string
	if !haveSmart {
		pkgs = append(pkgs, "smartmontools")
	}
	if !haveIPMI && hasBMC() {
		pkgs = append(pkgs, "ipmitool")
	}
	installPackages(pkgs)
}

// installPackages installs pkgs with the system's package manager.
func installPackages(pkgs []string) {
	if len(pkgs) == 0 {
		return
	}
	var cmd *exec.Cmd
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	switch {
	case has("apt-get"):
		cmd = exec.CommandContext(ctx, "apt-get", append([]string{"install", "-y", "-q", "--no-install-recommends"}, pkgs...)...)
		cmd.Env = append(os.Environ(), "DEBIAN_FRONTEND=noninteractive")
	case has("dnf"):
		cmd = exec.CommandContext(ctx, "dnf", append([]string{"install", "-y", "-q"}, pkgs...)...)
	case has("yum"):
		cmd = exec.CommandContext(ctx, "yum", append([]string{"install", "-y", "-q"}, pkgs...)...)
	case has("zypper"):
		cmd = exec.CommandContext(ctx, "zypper", append([]string{"-n", "install"}, pkgs...)...)
	case has("apk"):
		cmd = exec.CommandContext(ctx, "apk", append([]string{"add", "-q"}, pkgs...)...)
	case has("pkg"):
		cmd = exec.CommandContext(ctx, "pkg", append([]string{"install", "-y"}, pkgs...)...)
	default:
		return
	}
	out, err := cmd.CombinedOutput()
	if err != nil && cmd.Args[0] == "apt-get" {
		// Stale package lists, or the dpkg lock held by a daily apt run:
		// refresh (ignoring repos that refuse, like Proxmox's enterprise
		// one without a subscription), wait a little, and try once more.
		time.Sleep(20 * time.Second)
		upd, uerr := exec.CommandContext(ctx, "apt-get", "update", "-q", "-o", "Acquire::AllowReleaseInfoChange=true").CombinedOutput()
		retry := exec.CommandContext(ctx, "apt-get", cmd.Args[1:]...)
		retry.Env = cmd.Env
		out, err = retry.CombinedOutput()
		if err != nil && uerr != nil {
			out = append(out, []byte("\n(apt-get update: "+lastLine(upd)+")")...)
		}
	}
	if err != nil {
		fmt.Printf("autoconfig: couldn't install %s: %s\n", strings.Join(pkgs, ", "), lastLine(out))
		return
	}
	fmt.Printf("autoconfig: installed %s\n", strings.Join(pkgs, ", "))
}

func has(tool string) bool { _, ok := findTool(tool); return ok }

func lastLine(b []byte) string {
	l := strings.Split(strings.TrimSpace(string(b)), "\n")
	return l[len(l)-1]
}

func apacheInstalled() bool {
	for _, t := range []string{"apache2", "httpd", "apachectl"} {
		if _, ok := findTool(t); ok {
			return true
		}
	}
	return false
}

func exists(p string) bool { _, err := os.Stat(p); return err == nil }

func firstExisting(paths ...string) string {
	for _, p := range paths {
		if exists(p) {
			return p
		}
	}
	return ""
}

func dial(addr string) bool {
	c, err := net.DialTimeout("tcp", addr, time.Second)
	if err != nil {
		return false
	}
	c.Close()
	return true
}

func portFree(addr string) bool {
	l, err := net.Listen("tcp", addr)
	if err != nil {
		return false
	}
	l.Close()
	return true
}

func httpOK(url string) bool {
	return probePluginSettings(map[string]string{"type": "nginx", "url": url}) == nil
}

func probePluginSettings(s map[string]string) error {
	r := plugins.Collect(context.Background(), []plugins.Config{{Name: "probe", Type: s["type"], Settings: s}})
	if !r[0].Status.OK {
		return errors.New(r[0].Status.Error)
	}
	return nil
}

func fileExists(p string) bool { _, err := os.Stat(p); return err == nil }

// autoconfigTried, in the config dir, lists the services autoconfig has
// already tried to set up. Each gets one attempt when it's first seen: that
// can reload Apache or create a database login, and a plugin file someone
// deleted must stay deleted.
const autoconfigTried = ".autoconfig-tried"

// detectServices writes plugin files for services found on this server that
// have none yet, once per service. It returns the plugin types present.
func detectServices(dir, svcUser string, note func(bool, string)) map[string]bool {
	pdir := filepath.Join(dir, "plugins.d")
	have := pluginTypes(pdir)
	tried := map[string]bool{}
	triedFile := filepath.Join(dir, autoconfigTried)
	if b, err := os.ReadFile(triedFile); err == nil {
		for _, t := range strings.Fields(string(b)) {
			tried[t] = true
		}
	}
	for t := range have {
		tried[t] = true // configured already, by us or by hand
	}
	attempt := func(typ string) bool {
		if tried[typ] {
			return false
		}
		tried[typ] = true
		return true
	}
	try := func(typ, conf string, mode os.FileMode, group string, check bool) {
		path := filepath.Join(pdir, typ+".conf")
		if !writeNew(path, autoconfigNote+"\ntype = "+typ+"\n"+conf, mode, group) {
			return
		}
		if check {
			if err := probePlugin(path); err != nil {
				os.Remove(path)
				fmt.Printf("autoconfig: %s found but not readable (%v); skipped\n", typ, err)
				return
			}
		}
		have[typ] = true
		note(true, typ+" monitoring on")
	}

	if addr, pw := redisSettings(); !tried["redis"] && dial(addr) && attempt("redis") {
		if pw == "" {
			try("redis", "address = "+addr+"\n", 0o644, "", true)
		} else {
			try("redis", "address = "+addr+"\npassword = "+pw+"\n", 0o640, svcUser, true)
		}
	}
	// nginx too counts as tried only once it runs: installed and started
	// later, it's set up on a later run.
	if !tried["nginx"] && has("nginx") && nginxRunning() && attempt("nginx") {
		if url := nginxStatus(); url != "" {
			try("nginx", "url = "+url+"\n", 0o644, "", true)
		}
	}
	if !tried["apache"] && apacheInstalled() && dial("127.0.0.1:80") && attempt("apache") && apacheStatus() {
		try("apache", "url = http://127.0.0.1/server-status?auto\n", 0o644, "", true)
	}
	if sock := firstExisting("/var/run/docker.sock", "/run/docker.sock"); sock != "" && attempt("docker") {
		// The docker group is root-equivalent; the agent only reads container stats.
		addToGroup(svcUser, "docker")
		try("docker", "socket = "+sock+"\n", 0o644, "", false)
	}
	// Databases count as tried once a local server answers on its socket: a
	// client alone (an app server talking to a remote database) or a server
	// stopped for now is looked at again on the next run.
	if pg, _ := postgresSocket(); !tried["postgres"] && pg != "" && has("psql") && attempt("postgres") {
		if dsn := setupPostgres(svcUser); dsn != "" {
			try("postgres", "dsn = "+dsn+"\n", 0o644, "", false)
		}
	}
	if !tried["mysql"] && mysqlSocket() != "" && (has("mysql") || has("mariadb")) && attempt("mysql") {
		if dsn := setupMySQL(svcUser); dsn != "" {
			try("mysql", "dsn = "+dsn+"\n", 0o640, svcUser, true)
		}
	}
	recordMade(dir)
	var list []string
	for t := range tried {
		list = append(list, t)
	}
	sort.Strings(list)
	os.WriteFile(triedFile, []byte(strings.Join(list, "\n")+"\n"), 0o644)
	return have
}

// tried and markTried read and add to autoconfigTried outside detectServices.
func tried(dir, typ string) bool {
	b, _ := os.ReadFile(filepath.Join(dir, autoconfigTried))
	for _, t := range strings.Fields(string(b)) {
		if t == typ {
			return true
		}
	}
	return false
}

func markTried(dir, typ string) {
	if tried(dir, typ) {
		return
	}
	f, err := os.OpenFile(filepath.Join(dir, autoconfigTried), os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644)
	if err == nil {
		fmt.Fprintln(f, typ)
		f.Close()
	}
}
