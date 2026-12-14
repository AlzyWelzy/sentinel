//go:build !windows

package main

import (
	"bufio"
	"bytes"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
)

// What autoconfig made outside the agent's own files, so uninstall can take
// back exactly that and nothing a person set up: a status page file
// (always marked with autoconfigNote), Apache's status module, a database
// login that didn't exist before. One "kind value" per line.
const autoconfigMade = ".autoconfig-made"

// made collects this run's entries; detectServices writes them down.
var made []string

func recordMade(dir string) {
	if len(made) == 0 {
		return
	}
	f, err := os.OpenFile(filepath.Join(dir, autoconfigMade), os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o600)
	if err != nil {
		return
	}
	defer f.Close()
	for _, m := range made {
		fmt.Fprintln(f, m)
	}
	made = nil
}

// statusPageFiles are the places autoconfig writes status pages: checked on
// undo even without a record (installs from before the record existed).
var statusPageFiles = []string{
	"/etc/nginx/conf.d/sentinel-status.conf",
	"/usr/local/etc/nginx/conf.d/sentinel-status.conf",
	"/usr/pkg/etc/nginx/conf.d/sentinel-status.conf",
	"/etc/httpd/conf.d/sentinel-status.conf",
}

// ours: a file autoconfig wrote, still carrying its first line (someone who
// edits it is told to delete that line, and then it's theirs).
func ours(path string) bool {
	b, err := os.ReadFile(path)
	return err == nil && bytes.HasPrefix(b, []byte(autoconfigNote))
}

// undoAutoconfig removes what autoconfig set up outside the agent. It runs
// from uninstall while the config directory still exists, and never fails
// the uninstall: anything it can't undo is reported.
func undoAutoconfig(dir string) {
	var entries []string
	if f, err := os.Open(filepath.Join(dir, autoconfigMade)); err == nil {
		sc := bufio.NewScanner(f)
		for sc.Scan() {
			if line := strings.TrimSpace(sc.Text()); line != "" {
				entries = append(entries, line)
			}
		}
		f.Close()
	}
	for _, p := range statusPageFiles {
		entries = append(entries, "file "+p)
	}
	var reloadNginx, reloadApache bool
	seen := map[string]bool{}
	for i := len(entries) - 1; i >= 0; i-- { // newest first
		kind, value, _ := strings.Cut(entries[i], " ")
		if seen[entries[i]] {
			continue
		}
		seen[entries[i]] = true
		switch kind {
		case "file":
			if !ours(value) {
				continue
			}
			if err := os.Remove(value); err != nil {
				fmt.Printf("autoconfig: couldn't remove %s: %v\n", value, err)
				continue
			}
			fmt.Println("autoconfig: removed " + value)
			if strings.Contains(value, "nginx") {
				reloadNginx = true
			} else {
				reloadApache = true
			}
		case "apache-mod":
			if a2dis, ok := findTool("a2dismod"); ok && exec.Command(a2dis, "-q", value).Run() == nil {
				fmt.Println("autoconfig: turned Apache's " + value + " module off again")
				reloadApache = true
			}
		case "postgres-role":
			undoPostgresRole(value)
		case "mysql-user":
			undoMySQLUser()
		}
	}
	if reloadNginx && nginxRunning() {
		if nginx, ok := findTool("nginx"); ok {
			exec.Command(nginx, "-s", "reload").Run()
		}
	}
	if reloadApache {
		for _, name := range []string{"apachectl", "apache2ctl"} {
			if ctl, ok := findTool(name); ok {
				if exec.Command(ctl, "configtest").Run() == nil {
					exec.Command(ctl, "graceful").Run()
				}
				break
			}
		}
	}
	os.Remove(filepath.Join(dir, autoconfigMade))
}

// undoPostgresRole drops the login role autoconfig created. PostgreSQL
// refuses while the role owns anything, which keeps a role someone has
// since used for their own objects.
func undoPostgresRole(role string) {
	psql, ok := findTool("psql")
	if !ok {
		return
	}
	dir, port := postgresSocket()
	if dir == "" {
		fmt.Printf("autoconfig: PostgreSQL isn't running; the role %s is still there (DROP ROLE \"%s\")\n", role, role)
		return
	}
	owner, err := fileOwner(filepath.Join(dir, ".s.PGSQL."+port))
	if err != nil {
		return
	}
	env := []string{"PATH=/usr/local/bin:/usr/pkg/bin:/usr/bin:/bin", "HOME=/", "PGHOST=" + dir, "PGPORT=" + port}
	sql := fmt.Sprintf(`DROP ROLE IF EXISTS "%s";`, strings.ReplaceAll(role, `"`, `""`))
	if out, err := runAs(owner, env, sql, psql, "-X", "-q", "-w", "-v", "ON_ERROR_STOP=1", "-d", "postgres"); err != nil {
		fmt.Printf("autoconfig: the PostgreSQL role %s is still there: %s\n", role, firstLine(out, err))
		return
	}
	fmt.Println("autoconfig: dropped the PostgreSQL role " + role)
}

// undoMySQLUser drops 'sentinel'@'localhost', which autoconfig created.
func undoMySQLUser() {
	client, ok := findTool("mysql")
	if !ok {
		if client, ok = findTool("mariadb"); !ok {
			return
		}
	}
	sock := mysqlSocket()
	if sock == "" {
		fmt.Println("autoconfig: MySQL isn't running; the user 'sentinel'@'localhost' is still there")
		return
	}
	login, _, last := mysqlLogin(client, mysqlLogins(sock))
	if login == nil {
		fmt.Printf("autoconfig: the MySQL user 'sentinel'@'localhost' is still there: %s\n", strings.TrimSpace(string(last)))
		return
	}
	cmd := exec.Command(client, login...)
	cmd.Stdin = strings.NewReader("DROP USER IF EXISTS 'sentinel'@'localhost';\n")
	if out, err := cmd.CombinedOutput(); err != nil {
		fmt.Printf("autoconfig: the MySQL user 'sentinel'@'localhost' is still there: %s\n", firstLine(out, err))
		return
	}
	fmt.Println("autoconfig: dropped the MySQL user 'sentinel'@'localhost'")
}

// mysqlLogins: root over the socket, else Debian's maintenance login.
func mysqlLogins(sock string) [][]string {
	logins := [][]string{{"-u", "root", "--protocol=socket", "-S", sock}}
	if exists("/etc/mysql/debian.cnf") {
		logins = append(logins, []string{"--defaults-file=/etc/mysql/debian.cnf"})
	}
	return logins
}

// mysqlLogin is the first login that works, and whether 'sentinel'@'localhost'
// exists already; nil and the last error output when none works.
func mysqlLogin(client string, logins [][]string) (login []string, had bool, last []byte) {
	const q = "SELECT COUNT(*) FROM mysql.user WHERE user = 'sentinel' AND host = 'localhost';\n"
	for _, args := range logins {
		cmd := exec.Command(client, append(append([]string(nil), args...), "-N", "-B")...)
		cmd.Stdin = strings.NewReader(q)
		out, err := cmd.CombinedOutput()
		if err == nil {
			return args, strings.TrimSpace(string(out)) != "0", nil
		}
		last = out
	}
	return nil, false, last
}
