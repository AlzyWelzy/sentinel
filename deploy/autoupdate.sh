#!/bin/sh
# Deploys new Sentinel releases. Cron runs this every 15 minutes; a release
# is a v* tag in AlzyWelzy/sentinel, whose workflow publishes
# ghcr.io/alzywelzy/sentinel-{api,ingest,alerter}:<version>.
#
# When a newer version than SENTINEL_VERSION in prod.env has all three
# images: pull, migrate, redeploy, and watch for 3 minutes. If the services
# don't settle, prod.env goes back to the old version and the stack is
# redeployed (migrations are additive; the old version runs on them).
#
#   touch autoupdate.pause      skip runs
#   autoupdate.log              what happened
#   autoupdate.failed           a release that failed to migrate or settle
#                               here; it isn't tried again (delete the file
#                               to retry), a newer one is
# GHCR read credentials: ~/.docker/config.json (docker login ghcr.io), only
# needed while the images are private.
set -eu
cd "$(dirname "$0")"
exec 9>autoupdate.lock
flock -n 9 || exit 0
[ -e autoupdate.pause ] && exit 0

REPO=${REGISTRY_OWNER:-alzywelzy}
IMG=sentinel
log() { echo "[$(date -u '+%F %T')] $*" >>autoupdate.log; }

# Registry token from the stored docker login, or anonymous for public images.
auth=$(python3 -c 'import json,os;print(json.load(open(os.path.expanduser("~/.docker/config.json")))["auths"]["ghcr.io"]["auth"])' 2>/dev/null || true)
token() {
	curl -fsS ${auth:+-H "Authorization: Basic $auth"} \
		"https://ghcr.io/token?service=ghcr.io&scope=repository:$REPO/$IMG-$1:pull" |
		python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])'
}
tags() {
	curl -fsS -H "Authorization: Bearer $(token "$1")" "https://ghcr.io/v2/$REPO/$IMG-$1/tags/list?n=1000" |
		python3 -c 'import json,sys;print("\n".join(json.load(sys.stdin).get("tags") or []))' |
		grep -E '^[0-9]+\.[0-9]+\.[0-9]+$' || true
}

current=$(sed -n 's/^SENTINEL_VERSION=\([0-9.]*\).*/\1/p' prod.env)
newest=$(tags api | sort -t. -k1,1n -k2,2n -k3,3n | tail -1)
[ -n "$newest" ] || exit 0
[ "$newest" = "$current" ] && exit 0
# Retrying a failed release every run would take a dump each time.
[ "$(cat autoupdate.failed 2>/dev/null)" = "$newest" ] && exit 0
# Only move forward.
[ "$(printf '%s\n%s\n' "$current" "$newest" | sort -t. -k1,1n -k2,2n -k3,3n | tail -1)" = "$newest" ] || exit 0
for c in ingest alerter web; do
	tags "$c" | grep -qx "$newest" || exit 0 # not all published yet
done

log "== $current -> $newest"
for c in api ingest alerter; do
	docker pull -q "ghcr.io/$REPO/$IMG-$c:$newest" >>autoupdate.log 2>&1
done
agent=$(docker image inspect "ghcr.io/$REPO/$IMG-api:$newest" \
	--format '{{range .Config.Env}}{{println .}}{{end}}' | sed -n 's/^AGENT_VERSION=//p')
[ -n "$agent" ] && [ "$agent" != dev ] || { log "no AGENT_VERSION in the api image; skipped"; exit 1; }
tags agent | grep -qx "$agent" || exit 0 # agent image not published yet

deploy() {
	set -a; . ./prod.env; set +a
	TEMPO_CONFIG="$(sha256sum tempo/tempo.yml | cut -c1-8)"
	BACKUP_SCRIPT="$(sha256sum postgres/backup.sh | cut -c1-8)"
	RESTORE_CHECK="$(sha256sum postgres/restore-check.sh | cut -c1-8)"
	CADDY_CONFIG="$(sha256sum "caddy/${CADDYFILE:-Caddyfile.tunnel}" | cut -c1-8)"
	CLICKHOUSE_CONFIG="$(sha256sum clickhouse/small.xml | cut -c1-8)"
	INIT_ROLES="$(sha256sum postgres/init-roles.sh | cut -c1-8)"
	export TEMPO_CONFIG BACKUP_SCRIPT RESTORE_CHECK CADDY_CONFIG CLICKHOUSE_CONFIG INIT_ROLES
	# stack.override.yml is the installation's own: releases never replace it.
	set -- -c stack.yml
	[ -f stack.override.yml ] && set -- "$@" -c stack.override.yml
	docker stack deploy -q "$@" --with-registry-auth sentinel >>autoupdate.log 2>&1
}
settled() {
	# every sentinel service at its desired replica count...
	docker stack services sentinel --format '{{.Replicas}}' | awk -F/ '$1!=$2{bad=1} END{exit bad}' || return 1
	# ...and every running Sentinel task on the new version: Swarm rolls a
	# failing update back by itself, which would otherwise look settled.
	! docker stack ps sentinel --filter desired-state=running --format '{{.Image}}' |
		sed 's/@.*//' | grep "/$IMG-" | grep -qv ":$newest\$"
}
rollback() {
	log "$1; rolling back to $current"
	echo "$newest" >autoupdate.failed
	cp "prod.env.bak-$current" prod.env
	[ -f "deploy.bak-$current.tgz" ] && tar -xzf "deploy.bak-$current.tgz"
	deploy || log "deploying $current again failed too"
	exit 1
}

cp prod.env "prod.env.bak-$current"
# The release's own stack files (in its api image since 0.8.3); older images
# have none, and the current files stay.
rm -rf next && mkdir next
c=$(docker create "ghcr.io/$REPO/$IMG-api:$newest")
if docker cp "$c:/deploy/." next/ 2>/dev/null && [ -s next/stack.yml ]; then
	# What the release replaces, so a rollback puts it back (older
	# installations lack some of it).
	keep=""
	for f in stack.yml stack.direct.yml postgres tempo caddy clickhouse; do
		[ -e "$f" ] && keep="$keep $f"
	done
	# shellcheck disable=SC2086 # one word per file
	tar -czf "deploy.bak-$current.tgz" $keep
	cp -R next/. .
	log "stack files from $newest"
fi
docker rm "$c" >/dev/null
rm -rf next
# A release may need a new setting (0.10.0: CREDENTIALS_KEY). Without it the
# stack can't deploy, so stay put, before migrating, and say what's missing.
missing=""
# shellcheck disable=SC2016,SC2046 # the ${…:?} pattern is literal; the override is one word
for v in $(cat stack.yml $([ -f stack.override.yml ] && echo stack.override.yml) | grep -o '\${[A-Z_]*:?}' | tr -d '${}:?' | sort -u); do
	case $v in SENTINEL_VERSION | AGENT_VERSION | TEMPO_CONFIG | BACKUP_SCRIPT | RESTORE_CHECK | CADDY_CONFIG | CLICKHOUSE_CONFIG | INIT_ROLES) continue ;; esac
	grep -q "^$v=..*" prod.env || missing="$missing $v"
done
if [ -n "$missing" ]; then
	log "$newest needs these in prod.env:$missing (see DEPLOYMENT.md); staying on $current"
	[ -f "deploy.bak-$current.tgz" ] && tar -xzf "deploy.bak-$current.tgz"
	exit 1
fi
log "backup point before migrating"
mkdir -p backups
dump="backups/pre-$newest-$(date -u +%Y%m%dT%H%M%SZ).dump"
if ! docker exec "$(docker ps -qf name=sentinel_postgres | head -n 1)" sh -c \
	'pg_dump -U sentinel -Fc sentinel' >"$dump.part"; then
	rm -f "$dump.part"
	log "no database dump (is sentinel_postgres running on this node?); staying on $current"
	[ -f "deploy.bak-$current.tgz" ] && tar -xzf "deploy.bak-$current.tgz"
	exit 1
fi
mv "$dump.part" "$dump"
# The five newest are kept (the nightly backups are the long-term ones).
# shellcheck disable=SC2012 # names without spaces
ls -t backups/pre-*.dump | tail -n +6 | while read -r old; do rm -f "$old"; done

set -a; . ./prod.env; set +a
if ! docker run --rm --network sentinel_backend \
	-e DATABASE_OWNER_URL="postgresql+asyncpg://sentinel:$POSTGRES_PASSWORD@postgres:5432/sentinel" \
	"ghcr.io/$REPO/$IMG-api:$newest" alembic upgrade head >>autoupdate.log 2>&1; then
	log "migration failed; staying on $current"
	echo "$newest" >autoupdate.failed
	[ -f "deploy.bak-$current.tgz" ] && tar -xzf "deploy.bak-$current.tgz"
	exit 1
fi

sed -i "s/^SENTINEL_VERSION=.*/SENTINEL_VERSION=$newest/; s/^AGENT_VERSION=.*/AGENT_VERSION=$agent/" prod.env
# A deploy that fails (a setting the new stack refuses) mustn't leave
# prod.env on the new version with the old one running: the next run would
# see nothing to do.
deploy || rollback "deploy failed"
i=0
until settled; do
	i=$((i + 1))
	[ "$i" -le 18 ] || rollback "not healthy after 3 minutes"
	sleep 10
done
log "== live: $newest (agent $agent)"
docker image prune -af --filter "until=168h" >/dev/null 2>&1 || true
