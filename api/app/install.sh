#!/bin/sh
# Sentinel agent installer for Linux, FreeBSD, OpenBSD and NetBSD.
#   curl -fsSL __DOWNLOAD_URL__/install.sh | sh -s -- --key <install key> [--tags web,production]
#   (FreeBSD without curl: fetch -qo - ... | sh -s -- ...; OpenBSD: ftp -o - ... | sh -s -- ...)
#   ... | sh -s -- --uninstall [--keep-config]   removes the agent again
#   --evidence (IPDR collector) does the same for syslog on 514 and 601.
#   --traps lets the agent receive SNMP traps on UDP 162 (systemd and OpenRC:
#   the service gets only CAP_NET_BIND_SERVICE); without it, traps arrive on
#   1162. The choice is kept when the script runs again; --no-traps undoes it.
# As root it runs directly; otherwise it re-runs itself through sudo or doas.
#
# Served by the Sentinel API with the URLs below filled in from its config.
# Windows uses install.ps1 instead.
set -eu
# Non-interactive root shells (ssh, some sudo setups, NetBSD) often leave the
# sbin directories out of PATH, where useradd, service and friends live.
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH
export PATH

DOWNLOAD_URL="__DOWNLOAD_URL__"
INGEST_URL="__INGEST_URL__"
VERSION="__AGENT_VERSION__"

BIN=/usr/local/bin/sentinel-agent
STATE_DIR=/var/lib/sentinel
# Plugin and action files: written by root only, read by the agent.
CONFIG_DIR=/etc/sentinel
SERVICE=sentinel-agent
RC_SERVICE=sentinel_agent # rc.subr names can't contain dashes

die() { echo "sentinel: $*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

KEY=""
TAGS=""
LOGS=1
AUTO=1
UNINSTALL=0
KEEP_CONFIG=0
TRAPS=""
while [ $# -gt 0 ]; do
    case "$1" in
        --key) [ $# -ge 2 ] || die "--key needs a value"; KEY="$2"; shift 2 ;;
        --key=*) KEY="${1#*=}"; shift ;;
        --tags) [ $# -ge 2 ] || die "--tags needs a value"; TAGS="$2"; shift 2 ;;
        --tags=*) TAGS="${1#*=}"; shift ;;
        --no-logs) LOGS=0; shift ;;
        --no-autoconfig) AUTO=0; shift ;;
        --uninstall) UNINSTALL=1; shift ;;
        --keep-config) KEEP_CONFIG=1; shift ;;
        --traps | --evidence) TRAPS=1; shift ;;
        --no-traps) TRAPS=0; shift ;;
        *) die "unknown option: $1" ;;
    esac
done
[ -n "$KEY" ] || [ "$UNINSTALL" = 1 ] ||
    die "usage: install.sh --key <install key> [--tags a,b] [--no-logs] [--no-autoconfig] [--traps] [--evidence] | --uninstall [--keep-config]"

os=$(uname -s | tr '[:upper:]' '[:lower:]')
case "$os" in
    linux | freebsd | openbsd | netbsd) ;;
    *) die "this agent doesn't support $os yet" ;;
esac
case "$(uname -m)" in
    x86_64 | amd64) arch=amd64 ;;
    aarch64 | arm64) arch=arm64 ;;
    *) die "unsupported CPU architecture: $(uname -m)" ;;
esac
# OpenBSD convention: daemon accounts start with an underscore.
SERVICE_USER=sentinel
[ "$os" = openbsd ] && SERVICE_USER=_sentinel

fetch_url() {
    if have curl; then
        curl -fsSL -o "$2" "$1"
    elif have wget; then
        wget -qO "$2" "$1"
    elif [ "$os" = freebsd ] && have fetch; then
        fetch -qo "$2" "$1"
    elif [ "$os" = openbsd ] || [ "$os" = netbsd ]; then
        ftp -V -o "$2" "$1"
    else
        die "curl or wget is required"
    fi
}

# Not root: run again through sudo or doas. Root shells on many servers have
# no sudo at all, so the shown command pipes into plain sh and this steps up
# only when needed. Piped in, there's no file to re-run: fetch it again.
if [ "$(id -u)" -ne 0 ]; then
    for elevate in sudo doas; do have "$elevate" && break; elevate=""; done
    [ -n "$elevate" ] || die "run as root (no sudo or doas found)"
    self=$(mktemp)
    fetch_url "$DOWNLOAD_URL/install.sh" "$self"
    set -- ${KEY:+--key "$KEY"} ${TAGS:+--tags "$TAGS"}
    [ "$LOGS" = 1 ] || set -- "$@" --no-logs
    [ "$AUTO" = 1 ] || set -- "$@" --no-autoconfig
    [ "$UNINSTALL" = 1 ] && set -- "$@" --uninstall
    [ "$KEEP_CONFIG" = 1 ] && set -- "$@" --keep-config
    [ "$TRAPS" = 1 ] && set -- "$@" --traps
    [ "$TRAPS" = 0 ] && set -- "$@" --no-traps
    rc=0
    "$elevate" sh "$self" "$@" || rc=$?
    rm -f "$self"
    exit "$rc"
fi

# Everything install puts on the machine, on every init system it supports.
# The server stays listed in Sentinel (as not reporting) until it's removed
# there, so its history isn't lost by accident.
uninstall() {
    if have systemctl && [ -d /run/systemd/system ]; then
        for u in "$SERVICE" "$SERVICE-update.timer" "$SERVICE-watchdog.timer" "$SERVICE-hardware.timer"; do
            systemctl disable --now "$u" >/dev/null 2>&1 || true
        done
        rm -f /etc/systemd/system/$SERVICE.service /etc/systemd/system/$SERVICE-update.service \
            /etc/systemd/system/$SERVICE-update.timer /etc/systemd/system/$SERVICE-watchdog.service \
            /etc/systemd/system/$SERVICE-watchdog.timer /etc/systemd/system/$SERVICE-hardware.service \
            /etc/systemd/system/$SERVICE-hardware.timer
        rm -rf /etc/systemd/system/$SERVICE.service.d
        systemctl daemon-reload >/dev/null 2>&1 || true
    fi
    if [ -f /etc/init.d/$SERVICE ]; then
        rc-service "$SERVICE" stop >/dev/null 2>&1 || /etc/init.d/$SERVICE stop >/dev/null 2>&1 || true
        rc-update del "$SERVICE" default >/dev/null 2>&1 || true
        rm -f /etc/init.d/$SERVICE
    fi
    case "$os" in
        freebsd)
            service "$RC_SERVICE" onestop >/dev/null 2>&1 || true
            sysrc -q -x ${RC_SERVICE}_enable >/dev/null 2>&1 || true
            rm -f /usr/local/etc/rc.d/$RC_SERVICE ;;
        openbsd)
            rcctl stop "$RC_SERVICE" >/dev/null 2>&1 || true
            rcctl disable "$RC_SERVICE" >/dev/null 2>&1 || true
            rm -f /etc/rc.d/$RC_SERVICE ;;
        netbsd)
            /etc/rc.d/$RC_SERVICE stop >/dev/null 2>&1 || true
            sed -i.sentinel "/^${RC_SERVICE}=/d" /etc/rc.conf 2>/dev/null && rm -f /etc/rc.conf.sentinel
            rm -f /etc/rc.d/$RC_SERVICE ;;
    esac
    pkill -u "$SERVICE_USER" -f "$BIN run" 2>/dev/null || true
    if have crontab; then
        crontab -l 2>/dev/null | grep -v "# sentinel" | crontab - 2>/dev/null || true
    fi
    for d in /etc/sudoers.d /usr/local/etc/sudoers.d /usr/pkg/etc/sudoers.d; do
        rm -f "$d/sentinel" "$d/sentinel-hardware"
    done
    # What autoconfig set up outside the agent (status pages, database
    # logins it created). Kept with --keep-config: a reinstall reuses them.
    if [ "$KEEP_CONFIG" != 1 ] && [ -x "$BIN" ]; then
        "$BIN" autoconfig --undo --config-dir "$CONFIG_DIR" --user "$SERVICE_USER" || true
    fi
    rm -f "$BIN" "$BIN.old" "$BIN.new"
    rm -rf "$STATE_DIR" /var/cache/sentinel
    [ "$KEEP_CONFIG" = 1 ] || rm -rf "$CONFIG_DIR"
    if id "$SERVICE_USER" >/dev/null 2>&1; then
        case "$os" in
            freebsd) pw userdel "$SERVICE_USER" >/dev/null 2>&1 || true ;;
            *) if have userdel; then userdel "$SERVICE_USER" >/dev/null 2>&1 || true
               elif have deluser; then deluser "$SERVICE_USER" >/dev/null 2>&1 || true; fi ;;
        esac
    fi
    echo "Sentinel agent removed.$([ "$KEEP_CONFIG" = 1 ] && echo " $CONFIG_DIR was kept.")"
    echo "The server stays listed in Sentinel as not reporting until you remove it there."
}
[ "$UNINSTALL" = 1 ] && { uninstall; exit 0; }

sha256_of() {
    if have sha256sum; then
        sha256sum "$1" | cut -d' ' -f1
    elif have sha256; then
        sha256 -q "$1"
    else
        openssl dgst -sha256 -r "$1" | cut -d' ' -f1
    fi
}

create_user() {
    id "$SERVICE_USER" >/dev/null 2>&1 && return 0
    case "$os" in
        freebsd) pw useradd "$SERVICE_USER" -d /nonexistent -s /usr/sbin/nologin -c "Sentinel agent" ;;
        openbsd) useradd -d /var/empty -s /sbin/nologin -c "Sentinel agent" "$SERVICE_USER" ;;
        netbsd) useradd -d /nonexistent -s /sbin/nologin -c "Sentinel agent" "$SERVICE_USER" ;;
        *)
            if have useradd; then
                useradd --system --no-create-home --shell /usr/sbin/nologin "$SERVICE_USER"
            else
                adduser -S -D -H -s /sbin/nologin "$SERVICE_USER" # Alpine
            fi
            ;;
    esac
}

# Updates run as root on a schedule, separately from the unprivileged agent,
# which can't replace its own binary. $1, if given, is a watchdog command run
# every 5 minutes, for init systems that don't restart a crashed service.
schedule_updates_with_cron() {
    minute=$(awk 'BEGIN { srand(); print int(rand() * 60) }')
    # Hourly: the updater only downloads when a new version is advertised.
    { crontab -l 2>/dev/null | grep -v "sentinel" || true
      echo "$minute * * * * $BIN update --state-dir $STATE_DIR --restart $SERVICE >/dev/null 2>&1 # sentinel"
      if [ $# -gt 0 ]; then
          echo "* * * * * ($1) >/dev/null 2>&1 # sentinel watchdog"
      fi
    } | crontab -
}

# The config directory holds plugin files (database passwords) and the list
# of actions the dashboard may run, so the agent can read but never write it.
setup_config_dir() {
    mkdir -p "$CONFIG_DIR/plugins.d" "$CONFIG_DIR/scripts"
    chown root "$CONFIG_DIR" "$CONFIG_DIR/plugins.d" "$CONFIG_DIR/scripts"
    chmod 0755 "$CONFIG_DIR" "$CONFIG_DIR/plugins.d" "$CONFIG_DIR/scripts"
    # Ours, so rewritten on every install to describe this version.
    cat >"$CONFIG_DIR/README" <<'SENTINEL_README'
Sentinel agent configuration (root-owned; the agent only reads it).

The installer ran "sentinel-agent autoconfig", which found the services here
and wrote their files below. Run it again after installing new services;
"sentinel-agent autoconfig --off" stops it running on updates.

plugins.d/<name>.conf   one plugin per file, "key = value" lines:
    type = mysql        dsn = monitor:secret@tcp(127.0.0.1:3306)/
    type = postgres     dsn = postgres://monitor:secret@127.0.0.1:5432/postgres
    type = redis        address = 127.0.0.1:6379   (password = ...)
    type = nginx        url = http://127.0.0.1/nginx_status
    type = apache       url = http://127.0.0.1/server-status?auto
    type = docker       socket = /var/run/docker.sock  (add the agent's user to the docker group)
    type = prometheus   url = http://127.0.0.1:9100/metrics   (include = regexp)
    type = script       command = /etc/sentinel/scripts/my-metrics.sh  (prints "name value" lines)
    type = snmp         address = 10.0.0.2   community = public   (or version = 3, user, auth_*, priv_*)
                        interfaces = true    oids = ups_load=1.3.6.1.2.1.33.1.4.4.1.5.1
  Disk health (SMART) and board sensors (IPMI): sudo sentinel-agent enable-hardware
  Files holding passwords: chmod 0640 and chgrp them to the agent's group.
  Test them with: sentinel-agent plugins

actions.conf            actions the dashboard may run on this server. Manage with:
    sudo sentinel-agent allow-action restart-nginx -- /usr/bin/systemctl restart nginx
    sudo sentinel-agent allow-action --remove restart-nginx

logs.conf               log files to ship for log search (nothing is shipped without it):
    dir = /var/log      (every text log under it; rotated copies and binary files skipped)
    file = /var/log/myapp/app.log
    journal = true      (systemd journal; the agent's user is in systemd-journal)
    docker = true       (what running containers print; written when Docker is installed)
  New lines only, from when a file is first seen. The agent's user must be able
  to read the files (it's in the adm group, which covers most of /var/log).

apm.conf                receive OpenTelemetry traces from apps on this server:
    listen = 127.0.0.1:4318
  Then run your apps with OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
  (and OTEL_SERVICE_NAME=<name>); traces appear under APM in the dashboard.
SENTINEL_README
    chmod 0644 "$CONFIG_DIR/README"
}

install_systemd() {
    unit=/etc/systemd/system/$SERVICE.service
    # Keep an earlier --traps unless told otherwise.
    if [ -z "$TRAPS" ] && grep -q CAP_NET_BIND_SERVICE "$unit" 2>/dev/null; then TRAPS=1; fi
    caps=""
    [ "$TRAPS" = 1 ] && caps="# SNMP traps on 162, syslog on 514/601 (--traps, --evidence): this one capability only.
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE"
    cat >"$unit" <<EOF
[Unit]
Description=Sentinel monitoring agent
After=network-online.target
Wants=network-online.target

[Service]
User=$SERVICE_USER
ExecStart=$BIN run --state-dir $STATE_DIR
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=$STATE_DIR
$caps

[Install]
WantedBy=multi-user.target
EOF
    cat >/etc/systemd/system/$SERVICE-update.service <<EOF
[Unit]
Description=Update the Sentinel agent
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=$BIN update --state-dir $STATE_DIR --restart $SERVICE
EOF
    cat >/etc/systemd/system/$SERVICE-update.timer <<EOF
[Unit]
Description=Check for Sentinel agent updates hourly

[Timer]
OnBootSec=10min
OnUnitActiveSec=1h
RandomizedDelaySec=10min
Persistent=true

[Install]
WantedBy=timers.target
EOF
    systemctl daemon-reload
    systemctl enable "$SERVICE" >/dev/null 2>&1
    systemctl restart "$SERVICE"
    systemctl enable --now "$SERVICE-update.timer" >/dev/null 2>&1
    # Watchdog: Restart=always covers crashes, not `systemctl stop`; this
    # starts the agent again within a minute (a no-op while it runs). To
    # stop it for good: systemctl disable --now $SERVICE-watchdog.timer
    cat >/etc/systemd/system/$SERVICE-watchdog.service <<EOF
[Unit]
Description=Keep the Sentinel agent running

[Service]
Type=oneshot
ExecStart=/bin/systemctl start $SERVICE.service
EOF
    cat >/etc/systemd/system/$SERVICE-watchdog.timer <<EOF
[Unit]
Description=Start the Sentinel agent if it was stopped

[Timer]
OnBootSec=2min
OnUnitActiveSec=1min
AccuracySec=10s

[Install]
WantedBy=timers.target
EOF
    systemctl daemon-reload
    systemctl enable --now "$SERVICE-watchdog.timer" >/dev/null 2>&1
}

install_openrc() {
    if [ -z "$TRAPS" ] && grep -q cap_net_bind_service /etc/init.d/$SERVICE 2>/dev/null; then TRAPS=1; fi
    caps=""
    [ "$TRAPS" = 1 ] && caps='capabilities="^cap_net_bind_service"'
    cat >/etc/init.d/$SERVICE <<EOF
#!/sbin/openrc-run
description="Sentinel monitoring agent"
command="$BIN"
command_args="run --state-dir $STATE_DIR"
command_user="$SERVICE_USER"
command_background=true
pidfile="/run/$SERVICE.pid"
$caps
depend() { need net; }
EOF
    chmod 0755 /etc/init.d/$SERVICE
    rc-update add "$SERVICE" default >/dev/null
    rc-service "$SERVICE" restart
    schedule_updates_with_cron "rc-service $SERVICE status || rc-service $SERVICE start"
}

install_freebsd() {
    # daemon(8) supervises the agent: restarts it if it dies (-r), drops to
    # the service user (-u) and sends its output to syslog (-S).
    cat >/usr/local/etc/rc.d/$RC_SERVICE <<EOF
#!/bin/sh
# PROVIDE: $RC_SERVICE
# REQUIRE: NETWORKING
# KEYWORD: shutdown

. /etc/rc.subr

name=$RC_SERVICE
rcvar=${RC_SERVICE}_enable
load_rc_config \$name
: \${${RC_SERVICE}_enable:=NO}

pidfile=/var/run/${RC_SERVICE}.pid
command=/usr/sbin/daemon
command_args="-P \${pidfile} -r -S -T $SERVICE -u $SERVICE_USER $BIN run --state-dir $STATE_DIR"

run_rc_command "\$1"
EOF
    chmod 0555 /usr/local/etc/rc.d/$RC_SERVICE
    sysrc -q ${RC_SERVICE}_enable=YES >/dev/null
    service "$RC_SERVICE" restart >/dev/null 2>&1 || service "$RC_SERVICE" start
    schedule_updates_with_cron "/usr/sbin/service $RC_SERVICE status || /usr/sbin/service $RC_SERVICE start"
}

install_openbsd() {
    cat >/etc/rc.d/$RC_SERVICE <<EOF
#!/bin/ksh

daemon="$BIN"
daemon_flags="run --state-dir $STATE_DIR"
daemon_user="$SERVICE_USER"

. /etc/rc.d/rc.subr

rc_bg=YES
rc_reload=NO

rc_cmd \$1
EOF
    chmod 0555 /etc/rc.d/$RC_SERVICE
    rcctl enable "$RC_SERVICE"
    rcctl restart "$RC_SERVICE" >/dev/null
    schedule_updates_with_cron "/usr/sbin/rcctl check $RC_SERVICE || /usr/sbin/rcctl start $RC_SERVICE"
}

install_netbsd() {
    # NetBSD's rc.subr finds a service by executable name unless given a
    # pidfile, which would also match (and kill) `sentinel-agent update`
    # while it restarts the agent. The agent writes its own pidfile.
    cat >/etc/rc.d/$RC_SERVICE <<EOF
#!/bin/sh
# PROVIDE: $RC_SERVICE
# REQUIRE: NETWORKING DAEMON

\$_rc_subr_loaded . /etc/rc.subr

name="$RC_SERVICE"
rcvar=\$name
command="$BIN"
pidfile="$STATE_DIR/agent.pid"
start_cmd="${RC_SERVICE}_start"

${RC_SERVICE}_start()
{
    echo "Starting \${name}."
    su -m $SERVICE_USER -c "$BIN run --state-dir $STATE_DIR --pidfile \$pidfile >/dev/null 2>&1 &"
}

load_rc_config \$name
run_rc_command "\$1"
EOF
    chmod 0555 /etc/rc.d/$RC_SERVICE
    grep -q "^${RC_SERVICE}=" /etc/rc.conf 2>/dev/null || echo "${RC_SERVICE}=YES" >>/etc/rc.conf
    # An agent started by an older script has no pidfile; stop it by user.
    pkill -u "$SERVICE_USER" -f "$BIN run" 2>/dev/null || true
    service "$RC_SERVICE" start
    schedule_updates_with_cron "/usr/sbin/service $RC_SERVICE status || /usr/sbin/service $RC_SERVICE start"
}

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
asset="sentinel-agent-$os-$arch"
echo "Downloading $asset ($VERSION)..."
fetch_url "$DOWNLOAD_URL/agent/$VERSION/$asset" "$tmp/$asset"
fetch_url "$DOWNLOAD_URL/agent/$VERSION/$asset.sha256" "$tmp/$asset.sha256"
expected=$(cut -d' ' -f1 <"$tmp/$asset.sha256")
[ "$expected" = "$(sha256_of "$tmp/$asset")" ] || die "checksum mismatch for $asset"

mkdir -p "$(dirname "$BIN")"
install -m 0755 "$tmp/$asset" "$BIN"
create_user
mkdir -p "$STATE_DIR"
setup_config_dir
# Read-only access to system logs, for log checks: on Debian/Ubuntu they
# belong to the adm group, the journal to systemd-journal.
for g in adm systemd-journal; do
    if getent group "$g" >/dev/null 2>&1; then
        if have usermod; then usermod -aG "$g" "$SERVICE_USER" 2>/dev/null || true
        elif have adduser; then adduser "$SERVICE_USER" "$g" 2>/dev/null || true
        fi
    fi
done

# Detect what runs here (logs, Redis, nginx, Apache, Docker, PostgreSQL,
# MySQL, SMART/IPMI) and write its config; existing files are kept.
if [ "$AUTO" = 1 ]; then
    if [ "$LOGS" = 1 ]; then "$BIN" autoconfig --user "$SERVICE_USER" || true
    else "$BIN" autoconfig --user "$SERVICE_USER" --no-logs || true
    fi
else
    "$BIN" autoconfig --off
fi

"$BIN" register --url "$INGEST_URL" --key "$KEY" --tags "$TAGS" --state-dir "$STATE_DIR"
chown -R "$SERVICE_USER" "$STATE_DIR"
chmod 0700 "$STATE_DIR"

case "$os" in
    freebsd) install_freebsd ;;
    openbsd) install_openbsd ;;
    netbsd) install_netbsd ;;
    *)
        if have systemctl && [ -d /run/systemd/system ]; then
            install_systemd
        elif have rc-service; then
            install_openrc
        else
            die "no systemd or OpenRC found; start '$BIN run --state-dir $STATE_DIR' with your init system"
        fi
        ;;
esac

echo "Sentinel agent installed and running."
if [ "$TRAPS" = 1 ]; then
    case "$os" in
        freebsd | openbsd | netbsd)
            echo "SNMP traps: on $os the agent can't bind UDP 162 unprivileged; point devices at UDP 1162." ;;
        *) echo "Low ports allowed: SNMP traps on UDP 162, and on an IPDR collector syslog on 514 (UDP) and 601 (TCP); open them in this server's firewall for your devices." ;;
    esac
fi
