#!/bin/sh
# Try Sentinel with one command, on any machine with Docker:
#
#   curl -fsSL https://raw.githubusercontent.com/AlzyWelzy/sentinel/main/deploy/quickstart/quickstart.sh | sh
#
# Options go after `sh -s --` when piped (`... | sh -s -- --host 192.0.2.10`):
#
#   --dir DIR            where the trial lives (default ./sentinel)
#   --version V          image tag: latest (default) or a release such as 0.14.1
#   --host HOST          the name or address other machines reach this one by,
#                        so agents elsewhere can report (default localhost);
#                        a full URL (https://sentinel.example.com) is used as is,
#                        for a proxy of your own in front
#   --port PORT          the port Sentinel listens on (default 80)
#   --admin-email EMAIL  this address becomes superadmin once it signs up
#   --down               stop the trial and keep its data
#   --purge              remove the trial: containers, volumes, network, files
#
# For trying Sentinel, not for production: plain HTTP, no backups, and email
# goes to a Mailpit inbox in the trial instead of anyone's mailbox.
# DEPLOYMENT.md runs the real thing. Running it again keeps .env (secrets and
# data stay), updates the images and applies any options given.
set -eu

# Where the other files come from when this runs from a pipe; a fork or a
# mirror sets SENTINEL_RAW_URL.
REF=${SENTINEL_REF:-main}
RAW=${SENTINEL_RAW_URL:-https://raw.githubusercontent.com/AlzyWelzy/sentinel/$REF/deploy/quickstart}
REGISTRY=${REGISTRY:-ghcr.io/alzywelzy}
PROJECT=sentinel-trial

dir=${SENTINEL_DIR:-}
version=${SENTINEL_VERSION:-}
host=""
port=""
admin=""
action=up

say() { printf '%s\n' "$*"; }
die() {
	printf 'quickstart: %s\n' "$*" >&2
	exit 1
}
need_arg() { if [ "$#" -lt 2 ] || [ -z "$2" ]; then die "$1 needs a value"; fi; }
val() { # --opt=VALUE: sets $v, refusing an empty value
	v=${1#*=}
	[ -n "$v" ] || die "${1%%=*} needs a value"
}

while [ "$#" -gt 0 ]; do
	case $1 in
	--dir) need_arg "$@"; dir=$2; shift ;;
	--dir=*) val "$1"; dir=$v ;;
	--version) need_arg "$@"; version=$2; shift ;;
	--version=*) val "$1"; version=$v ;;
	--host) need_arg "$@"; host=$2; shift ;;
	--host=*) val "$1"; host=$v ;;
	--port) need_arg "$@"; port=$2; shift ;;
	--port=*) val "$1"; port=$v ;;
	--admin-email) need_arg "$@"; admin=$2; shift ;;
	--admin-email=*) val "$1"; admin=$v ;;
	--down) action=down ;;
	--purge) action=purge ;;
	-h | --help)
		if [ -f "$0" ]; then
			sed -n '2,/^set -eu/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'
		else
			say "Options: https://github.com/AlzyWelzy/sentinel/blob/main/deploy/quickstart/quickstart.sh"
		fi
		exit 0
		;;
	*) die "unknown option: $1 (try --help)" ;;
	esac
	shift
done

case $port in
'') ;;
*[!0-9]* | 0*) die "--port takes a number from 1 to 65535" ;;
*) if [ "${#port}" -gt 5 ] || [ "$port" -gt 65535 ]; then die "--port takes a number from 1 to 65535"; fi ;;
esac
case $version in '' | latest | [0-9]*.[0-9]*.[0-9]*) ;; *) die "--version takes latest or X.Y.Z" ;; esac
case $admin in '' | *@*.*) ;; *) die "--admin-email takes an email address" ;; esac
case $admin$host in *[!][A-Za-z0-9@._:/+-]*) die "unexpected characters in --host or --admin-email" ;; esac
# A bare IPv6 address goes in brackets in a URL; a port goes in --port.
case $host in
*://* | \[*\]) ;;
*:*:*) host="[$host]" ;;
*:*) die "--host takes a name or address without a port; give the port with --port" ;;
esac

# The script's own folder, when it runs from a file (a checkout, or the copy
# it leaves in the trial's folder) rather than from a pipe.
here=""
case $0 in */quickstart.sh | quickstart.sh) here=$(cd "$(dirname "$0")" && pwd) ;; esac
if [ -z "$dir" ]; then
	if [ -n "$here" ] && grep -q '^SENTINEL_TRIAL=1' "$here/.env" 2>/dev/null; then
		dir=$here
	else
		dir=./sentinel
	fi
fi

# ── Docker ───────────────────────────────────────────────────────────────────
command -v docker >/dev/null 2>&1 || die "Docker is needed: https://docs.docker.com/get-docker/"
docker info >/dev/null 2>&1 || die "Docker isn't running, or this user can't reach it (try sudo, or add yourself to the docker group)"
docker compose version >/dev/null 2>&1 || die "Docker Compose v2 is needed (the 'docker compose' plugin)"

compose() { (cd "$dir" && docker compose "$@"); }

if [ "$action" = up ]; then
	# One trial per machine: the Compose project name is fixed, so a second
	# folder would take over the first one's containers and volumes, whose
	# database then refuses the second folder's passwords.
	here_p=$(if cd "$dir" 2>/dev/null; then pwd -P; fi)
	owner=$(docker ps -a --filter "label=com.docker.compose.project=$PROJECT" \
		--format '{{.Label "com.docker.compose.project.working_dir"}}' | sort -u | head -n 1)
	if [ -n "$owner" ] && [ "$(cd "$owner" 2>/dev/null && pwd -P || true)" != "$here_p" ]; then
		die "a trial already runs from $owner: run that one (sh $owner/quickstart.sh), or remove it first with --purge"
	fi
	vols=$(docker volume ls -q --filter "label=com.docker.compose.project=$PROJECT")
	if [ -z "$owner" ] && [ -n "$vols" ] && ! grep -q '^SENTINEL_TRIAL=1' "$dir/.env" 2>/dev/null; then
		die "Docker still holds an earlier trial's data (stopped with --down, or its folder removed): start it from its folder, or remove it first with --purge"
	fi
	# The images take a few GB, and a disk that fills while pulling can stop
	# Docker answering. Only where Docker's folder is on this machine (not in
	# Docker Desktop's VM).
	root=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)
	if [ -n "$root" ] && [ -d "$root" ]; then
		free_kb=$(df -Pk "$root" 2>/dev/null | awk 'NR == 2 { print $4 }')
		case $free_kb in '' | *[!0-9]*) ;; *)
			if [ "$free_kb" -lt 5000000 ]; then
				low="less than 5 GB free for Docker at $root; the images need a few GB (docker system prune frees unused ones)"
				# A first start stops; a trial already there just hears about it.
				[ -n "$vols" ] || die "$low"
				printf 'quickstart: warning: %s\n' "$low" >&2
			fi
			;;
		esac
	fi
fi

if [ "$action" != up ]; then
	# Only a folder this script set up (its .env says so) is touched.
	trial=0
	grep -q '^SENTINEL_TRIAL=1' "$dir/.env" 2>/dev/null && [ -f "$dir/compose.yml" ] && trial=1
	if [ "$trial" = 1 ]; then
		if [ "$action" = down ]; then
			compose down
		else
			compose down --volumes --remove-orphans
		fi
	else
		# The files are gone; the project name still finds what's left (run
		# from / so no other compose file is read).
		if [ "$action" = down ]; then
			(cd / && docker compose -p "$PROJECT" down)
		else
			(cd / && docker compose -p "$PROJECT" down --volumes --remove-orphans)
		fi
	fi
	if [ "$action" = purge ] && [ "$trial" = 1 ]; then
		# Only what quickstart.sh put there; the folder goes if that empties it.
		(cd "$dir" && rm -rf .env .env.tmp compose.yml Caddyfile quickstart.sh postgres tempo clickhouse)
		rmdir "$dir" 2>/dev/null || true
		say "Removed the trial (its images stay: docker image prune -a removes unused ones)."
	elif [ "$action" = purge ]; then
		say "Removed the trial's containers, volumes and network."
	else
		say "Stopped. Start again with the same command; the data is kept."
	fi
	exit 0
fi

# ── Files ────────────────────────────────────────────────────────────────────
mkdir -p "$dir"
dir=$(cd "$dir" && pwd)
# The trial writes .env, compose.yml and replaces postgres/, tempo/ and
# clickhouse/: only in a new or empty folder, or its own.
if [ -n "$(ls -A "$dir")" ] && ! grep -q '^SENTINEL_TRIAL=1' "$dir/.env" 2>/dev/null; then
	die "$dir already has files of something else; pick a new or empty --dir"
fi

fetch() { # URL FILE
	if command -v curl >/dev/null 2>&1; then
		curl -fsSL "$1" -o "$2"
	elif command -v wget >/dev/null 2>&1; then
		wget -qO "$2" "$1"
	else
		die "curl or wget is needed"
	fi
}
# From the checkout this runs in, or else from GitHub at SENTINEL_REF (also
# when the copy in the trial's folder runs, so updates bring new files). A
# trial pinned to a release takes that release's files first: main's could
# expect newer images.
pin=$version
[ -n "$pin" ] || pin=$(sed -n 's/^SENTINEL_VERSION=//p' "$dir/.env" 2>/dev/null | tail -n 1)
raw_pinned=
if [ -z "${SENTINEL_REF:-}" ] && [ -z "${SENTINEL_RAW_URL:-}" ] && [ -n "$pin" ] && [ "$pin" != latest ]; then
	raw_pinned=https://raw.githubusercontent.com/AlzyWelzy/sentinel/v${pin#v}/deploy/quickstart
fi
for f in compose.yml Caddyfile quickstart.sh; do
	if [ -n "$here" ] && [ "$here" != "$dir" ] && [ -f "$here/$f" ]; then
		cp "$here/$f" "$dir/$f"
	elif [ -n "$raw_pinned" ] && fetch "$raw_pinned/$f" "$dir/$f.tmp" 2>/dev/null; then
		mv "$dir/$f.tmp" "$dir/$f"
	elif fetch "$RAW/$f" "$dir/$f.tmp" 2>/dev/null; then
		mv "$dir/$f.tmp" "$dir/$f"
	else
		rm -f "$dir/$f.tmp"
		[ -f "$dir/$f" ] || die "couldn't download $f from $RAW"
		say "Couldn't download $f; keeping the one there."
	fi
done

# ── Settings (.env) ──────────────────────────────────────────────────────────
env_file=$dir/.env
getenv() { sed -n "s/^$1=//p" "$env_file" 2>/dev/null | tail -n 1; }
setenv() { # KEY VALUE: replace the line, or add it; the file keeps its mode
	if grep -q "^$1=" "$env_file"; then
		awk -v k="$1" -v v="$2" 'index($0, k "=") == 1 { print k "=" v; next } { print }' \
			"$env_file" >"$env_file.tmp"
		cat "$env_file.tmp" >"$env_file"
		rm -f "$env_file.tmp"
	else
		printf '%s=%s\n' "$1" "$2" >>"$env_file"
	fi
}
secret() {
	if command -v openssl >/dev/null 2>&1; then
		openssl rand -hex 32
	else
		od -An -N32 -tx1 /dev/urandom | tr -d ' \n'
		echo
	fi
}

if [ ! -f "$env_file" ]; then
	(
		umask 077
		cat >"$env_file" <<EOF
# Sentinel trial settings, written by quickstart.sh (which keeps this file
# when it runs again). Secrets stay here: don't share it.
SENTINEL_TRIAL=1
EOF
	)
fi
for k in AUTH_SECRET CREDENTIALS_KEY ACK_SIGNING_SECRET WEBHOOK_SIGNING_SECRET \
	POSTGRES_PASSWORD SENTINEL_APP_PASSWORD SENTINEL_SERVICE_PASSWORD CLICKHOUSE_PASSWORD; do
	[ -n "$(getenv "$k")" ] || setenv "$k" "$(secret)"
done
[ -n "$(getenv MAILPIT_PASSWORD)" ] || setenv MAILPIT_PASSWORD "$(secret | cut -c1-16)"

[ -n "$version" ] && setenv SENTINEL_VERSION "$version"
[ -n "$(getenv SENTINEL_VERSION)" ] || setenv SENTINEL_VERSION latest
[ -n "$(getenv REGISTRY)" ] || setenv REGISTRY "$REGISTRY"
REGISTRY=$(getenv REGISTRY)
version=$(getenv SENTINEL_VERSION)

# A port something else holds would stop the start halfway, after the pull:
# check first (unless the trial's own Caddy has it), and keep the old port.
want=${port:-$(getenv SENTINEL_PORT)}
want=${want:-80}
held=$(docker ps --filter "label=com.docker.compose.project=$PROJECT" \
	--filter label=com.docker.compose.service=caddy --format '{{.Ports}}')
case $held in *":$want->"*) ;; *)
	if command -v curl >/dev/null 2>&1; then
		rc=0
		curl -s -o /dev/null --max-time 3 "http://127.0.0.1:$want/" || rc=$?
		[ "$rc" = 7 ] || die "port $want is taken by something else on this machine; pick another with --port"
	fi
	;;
esac
[ -n "$port" ] && setenv SENTINEL_PORT "$port"
[ -n "$(getenv SENTINEL_PORT)" ] || setenv SENTINEL_PORT 80
port=$(getenv SENTINEL_PORT)
[ -n "$host" ] && setenv SENTINEL_HOST "$host"
host=$(getenv SENTINEL_HOST)

# Without --host only this machine can open it; with one, every interface.
case $host in
'' | localhost | 127.0.0.1)
	base=http://localhost
	setenv SENTINEL_BIND 127.0.0.1
	;;
*://*)
	base=${host%/}
	setenv SENTINEL_BIND 0.0.0.0
	;;
*)
	base=http://$host
	setenv SENTINEL_BIND 0.0.0.0
	;;
esac
case $host in *://*) ;; *) [ "$port" = 80 ] || base=$base:$port ;; esac
setenv PUBLIC_APP_URL "$base"

if [ -n "$admin" ]; then
	setenv SUPERADMIN_EMAILS "$admin"
	setenv VAPID_EMAIL "$admin"
fi

# ── Images ───────────────────────────────────────────────────────────────────
say "Pulling Sentinel $version (a few GB the first time)..."
# The api image first: it names the agent version the others are told about.
api_image=$REGISTRY/sentinel-api:$version
docker pull -q "$api_image" >/dev/null || die "couldn't pull $api_image"
agent=$(docker image inspect "$api_image" --format '{{range .Config.Env}}{{println .}}{{end}}' |
	sed -n 's/^AGENT_VERSION=//p')
[ -n "$agent" ] || die "no AGENT_VERSION in $api_image"
setenv AGENT_VERSION "$agent"
compose pull --quiet

# Web Push keys, made once by the alerter image.
if [ -z "$(getenv VAPID_PRIVATE_KEY)" ]; then
	keys=$(docker run --rm "$REGISTRY/sentinel-alerter:$version" vapid) || die "couldn't make Web Push keys"
	setenv VAPID_PUBLIC_KEY "$(printf '%s\n' "$keys" | sed -n 's/^VAPID_PUBLIC_KEY=//p')"
	setenv VAPID_PRIVATE_KEY "$(printf '%s\n' "$keys" | sed -n 's/^VAPID_PRIVATE_KEY=//p')"
fi

# The database roles, Tempo and ClickHouse settings of this very release,
# from its api image (where autoupdate.sh finds them too).
c=$(docker create "$api_image")
for d in postgres tempo clickhouse; do
	rm -rf "${dir:?}/$d"
	docker cp "$c:/deploy/$d" "$dir/$d" >/dev/null || {
		docker rm "$c" >/dev/null
		die "the api image has no /deploy/$d"
	}
done
docker rm "$c" >/dev/null
chmod -R a+rX "$dir/postgres" "$dir/tempo" "$dir/clickhouse"

# ── Start ────────────────────────────────────────────────────────────────────
say "Starting (the first start migrates the database)..."
compose up -d --remove-orphans

probe() {
	if command -v curl >/dev/null 2>&1; then
		curl -fsS -o /dev/null --max-time 5 "$1"
	else
		wget -q -O /dev/null -T 5 "$1"
	fi
}
local_url=http://127.0.0.1:$port
i=0
until probe "$local_url/api/healthz" 2>/dev/null && probe "$local_url/login" 2>/dev/null; do
	i=$((i + 1))
	if [ "$i" -gt 90 ]; then
		compose ps -a
		die "Sentinel didn't answer within 3 minutes; see: cd $dir && docker compose logs"
	fi
	sleep 2
done

mailpit_password=$(getenv MAILPIT_PASSWORD)
admin=$(getenv SUPERADMIN_EMAILS)
cat <<EOF

Sentinel is running: $base

  Sign up:  $base/signup
  Email:    $base/mailpit (user sentinel, password $mailpit_password)
            Sign-up links and alerts land here, not in real mailboxes.
EOF
[ -n "$admin" ] && say "  Admin:    $admin becomes superadmin once it signs up and confirms."
if [ "$(getenv SENTINEL_BIND)" = 127.0.0.1 ]; then
	say ""
	say "  Only this machine can open it. For agents on other machines, run again"
	say "  with --host and this machine's address or name."
fi
say ""
say "  Stop:    sh $dir/quickstart.sh --down     (keeps the data)"
if [ "$version" = latest ]; then
	say "  Update:  sh $dir/quickstart.sh            (pulls newer images)"
else
	say "  Update:  sh $dir/quickstart.sh --version latest   (this stays on $version)"
fi
cat <<EOF
  Remove:  sh $dir/quickstart.sh --purge    (containers, volumes and files)

This is a trial: plain HTTP, no backups. DEPLOYMENT.md sets up the real thing.
EOF
