# Deployment

How to run your own Sentinel on one server: Docker Swarm with a single node, Caddy in front
(with its own HTTPS certificates, or behind a Cloudflare Tunnel), and
nightly backups that are restored to prove they work. Everything here is
free software; you need a server, a domain and an SMTP account. The same stack scales
to more nodes later (section 11: the stateless services spread out; the stores stay
on the node labelled `sentinel.db`).

## Try it

To look around before deploying, one command runs everything on one
machine with Docker and Compose v2, from the published images:

```sh
curl -fsSL https://raw.githubusercontent.com/AlzyWelzy/sentinel/main/deploy/quickstart/quickstart.sh | sh
# options go after sh -s --, for example:
curl -fsSL https://raw.githubusercontent.com/AlzyWelzy/sentinel/main/deploy/quickstart/quickstart.sh | sh -s -- --host 192.0.2.10 --admin-email you@example.com
```

It writes `./sentinel` (`--dir`): `compose.yml`, a Caddyfile, and `.env`
with freshly generated secrets, then starts the stack as the Compose project
`sentinel-trial` and waits for `/api/healthz`. One Caddy on port 80
(`--port`) serves the app, `/api`, ingest (`/v1`, `/push`), installers and
agent binaries, and Mailpit at `/mailpit`, where every email lands (the user
and password are printed at the end). Without `--host` only that machine can
open it; with `--host` (an address or name, or a full URL behind a proxy of
your own) it listens on every interface and agents elsewhere can report.
`--admin-email` makes that address superadmin once it signs up, and
`--version` picks a release instead of `latest`.

Running it again keeps `.env` and the data, pulls newer images (a release
picked with `--version` stays until you give another, or `--version latest`)
and applies any new options. `sh sentinel/quickstart.sh --down` stops it,
`--purge` removes its containers, volumes, network and files. There's one
trial per machine: it won't start a second folder while another one's
containers or data are there (run that folder's `quickstart.sh`, or
`--purge` it first), nor write into a folder with other files in it.

It's for trying Sentinel, not for production: plain HTTP, no backups, no
real email, and `ENVIRONMENT=development` (production mode insists on
HTTPS). For anything you rely on, follow the steps below.

## 1. Server

- Ubuntu 24.04 LTS or Debian 13, 4 vCPU / 8 GB RAM / 80 GB SSD is enough
  for a few hundred servers at 30 s; metrics take roughly 1 GB per 100
  servers per month at 90 days' retention.
- Open ports: 80 and 443 when Caddy serves the hostnames itself; none but
  SSH (by key) behind a Cloudflare Tunnel.
- Install Docker Engine, then:

```sh
# the server's private address, so more nodes can join later (section 11;
# its public one if it has no private network)
docker swarm init --advertise-addr <private IP>
docker node update --label-add sentinel.db=true "$(docker node ls -q)"
```

Every service in the stack caps its container logs (5 files of 10 MB);
anything else you run on the server keeps Docker's default, which never
rotates, unless `/etc/docker/daemon.json` sets `log-opts`.

## 2. The way in

Sentinel uses three hostnames. Use any names under your own domain; this
guide writes them as below:

| Name | Serves |
|---|---|
| `sentinel.example.com` (`APP_HOST`) | the web app, and the API under `/api` |
| `sentinel-ingest.example.com` (`INGEST_HOST`) | agents |
| `sentinel-get.example.com` (`DOWNLOAD_HOST`) | `install.sh`, `install.ps1`, agent binaries |

There are two ways to bring traffic in.

### Caddy with its own certificates (simplest)

Point A/AAAA records for the three names at the server, open 80 and 443
(TCP, and UDP 443 for HTTP/3), and after step 4:

```sh
cd /srv/sentinel
cp stack.direct.yml stack.override.yml    # Caddy on 80/443, no tunnel
echo CADDYFILE=Caddyfile >> prod.env
```

`stack.override.yml` is yours: releases never replace it, and every deploy
(and `autoupdate.sh`) applies it after `stack.yml`, so put any other local
change there too. Leave `TUNNEL_TOKEN` empty. Caddy gets certificates from Let's Encrypt itself, customers'
status page domains included (on-demand TLS, only for domains a published
page has verified). If the domain is on Cloudflare, keep these records DNS
only (grey cloud): behind Cloudflare's proxy without the tunnel, every
visitor would arrive from a Cloudflare address.

### A Cloudflare Tunnel (no open ports)

The server publishes no ports. `cloudflared` (in the stack) keeps an
outbound connection to Cloudflare, and Cloudflare sends the three hostnames
down it to Caddy. Cloudflare's free edge certificate covers one level
below the zone (`*.example.com`), so use names like
`sentinel-ingest.example.com`, not `ingest.sentinel.example.com`.

Set it up once (Cloudflare dashboard › Zero Trust › Networks › Tunnels, or
the API with a token that may edit tunnels and the zone's DNS):

1. Create a tunnel (`sentinel`, managed in Cloudflare) and copy its token
   into `TUNNEL_TOKEN`.
2. Public hostnames: each of the three, and `sentinel-customers.example.com`,
   to `http://caddy:80`; a catch-all rule to `http://caddy:80` too, for
   customers' status page domains.
3. DNS: each hostname a **proxied** CNAME to `<tunnel id>.cfargotunnel.com`
   (the dashboard does this when you add a public hostname).
4. The server's firewall needs nothing open but SSH.

Cloudflare terminates TLS. Caddy (`caddy/Caddyfile.tunnel`) takes the
visitor's address from `CF-Connecting-IP` (only cloudflared can reach it)
and hands the services that address alone, so sign-up limits and lockouts
count real visitors. Agents' pushes stay under Cloudflare's 100 MB request
limit (ingest takes 34 MB at most). Keep Bot Fight Mode off for the
ingest and get hostnames: agents and installers aren't browsers.

**Status pages on customers' own domains** go through Cloudflare for SaaS:
enable it on the zone (SSL/TLS › Custom Hostnames), set the fallback origin
to `sentinel-customers.example.com`, and give Sentinel `CF_API_TOKEN` (SSL
and Certificates: Edit on the zone), `CF_ZONE_ID` and
`STATUS_DOMAIN_TARGET=sentinel-customers.example.com`. A customer adds a TXT
record (`_sentinel.<their domain>`) and a CNAME to that target, then presses
Verify; Sentinel adds the custom hostname and Cloudflare issues its
certificate. (The first 100 custom hostnames are free.)

## 3. Email

Pick an SMTP server or a provider with an SMTP relay (Amazon SES, Postmark,
Resend, Mailgun). For the sending domain (the domain in `SMTP_FROM`):

- **SPF:** `TXT @ "v=spf1 include:<provider's include> -all"`
- **DKIM:** the CNAME or TXT records the provider gives you.
- **DMARC:** `TXT _dmarc "v=DMARC1; p=quarantine; rua=mailto:you@example.com"`,
  moving to `p=reject` once reports are clean.

Sentinel marks a contact undeliverable when the mail server refuses the
recipient during sending. With Resend, bounces and complaints reported
later are handled too: set `RESEND_WEBHOOK_SECRET` and add the webhook
`https://<APP_HOST>/api/webhooks/resend` with `email.bounced` and
`email.complained`. With other providers, watch their bounce dashboard.

## 4. Configure

```sh
git clone https://github.com/AlzyWelzy/sentinel.git /srv/sentinel-src
mkdir -p /srv/sentinel && cp -R /srv/sentinel-src/deploy/. /srv/sentinel/
cd /srv/sentinel
cp production.env.example prod.env && chmod 600 prod.env
```

Fill in `prod.env`. `SENTINEL_VERSION` is the release to run (the
example's may be older than the newest), and `AGENT_VERSION` the agent that
release carries (agents download it from the api image):

```sh
docker pull ghcr.io/alzywelzy/sentinel-api:<version>
docker image inspect ghcr.io/alzywelzy/sentinel-api:<version> \
  --format '{{range .Config.Env}}{{println .}}{{end}}' | sed -n 's/^AGENT_VERSION=//p'
```

Generate every secret with `openssl rand -hex 32`:
`AUTH_SECRET`, `CREDENTIALS_KEY`, `POSTGRES_PASSWORD`, `SENTINEL_APP_PASSWORD`,
`SENTINEL_SERVICE_PASSWORD`, `WEBHOOK_SIGNING_SECRET`, `ACK_SIGNING_SECRET`,
`CLICKHOUSE_PASSWORD`.
Keep a copy of `CREDENTIALS_KEY` with your backups: the network device
credentials in a database dump can't be read without it.
Then:

- `SUPERADMIN_EMAILS`: your own address.
- `TURNSTILE_SITE_KEY` / `TURNSTILE_SECRET_KEY` from Cloudflare (free), or
  `CAPTCHA_DISABLED=true` for a private install with sign-up off.
- Web Push keys, once:
  `docker run --rm ghcr.io/alzywelzy/sentinel-alerter:<version> vapid`.
- Optional: sign in with Google or GitHub (below).

### Sign in with Google or GitHub

Optional, and off until you add a provider's client id and secret. People
can then sign up and sign in with that provider as well as with a password,
and link or unlink providers under Your account. A provider's address must
be verified there; it's linked to an existing Sentinel account only when
that account's address is verified too. Two-factor sign-in still asks for
its code.

The redirect URI is `https://<APP_HOST>/api/auth/oauth/<provider>/callback`
(from `PUBLIC_APP_URL`; Caddy already sends `/api/*` to the API).

- **Google:** in Google Cloud Console, APIs & Services → OAuth consent
  screen (External, scopes `openid`, `email`, `profile`), then Credentials →
  Create credentials → OAuth client ID → Web application, with the
  authorised redirect URI
  `https://<APP_HOST>/api/auth/oauth/google/callback`. Set
  `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.
- **GitHub:** Settings → Developer settings → OAuth Apps → New OAuth App
  (for an organisation: the organisation's settings), homepage
  `https://<APP_HOST>`, authorisation callback URL
  `https://<APP_HOST>/api/auth/oauth/github/callback`. Generate a client
  secret and set `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET`.

Deploy again; the buttons appear on the sign-in, sign-up and invitation
pages. For local development, register
`http://localhost:3000/api/auth/oauth/<provider>/callback` on a separate
app and put the values in `deploy/.env`.

The registry is public by default for GitHub packages of a public repo; for
a private one, `docker login ghcr.io` with a read-only token first.

## 5. Deploy

```sh
cd /srv/sentinel
set -a; . ./prod.env; set +a
export TEMPO_CONFIG=$(sha256sum tempo/tempo.yml | cut -c1-8)
export BACKUP_SCRIPT=$(sha256sum postgres/backup.sh | cut -c1-8)
export RESTORE_CHECK=$(sha256sum postgres/restore-check.sh | cut -c1-8)
export CADDY_CONFIG=$(sha256sum caddy/${CADDYFILE:-Caddyfile.tunnel} | cut -c1-8)
export CLICKHOUSE_CONFIG=$(sha256sum clickhouse/small.xml | cut -c1-8)
export INIT_ROLES=$(sha256sum postgres/init-roles.sh | cut -c1-8)
docker stack deploy -c stack.yml $([ -f stack.override.yml ] && echo -c stack.override.yml) \
  --with-registry-auth sentinel

# Migrations, before relying on a new release's code. The first time, wait
# for Postgres to start (the api and jobs restart until the schema exists):
until docker exec "$(docker ps -qf name=sentinel_postgres | head -n 1)" \
  pg_isready -h 127.0.0.1 -U sentinel -q 2>/dev/null; do sleep 2; done
docker run --rm --network sentinel_backend \
  -e DATABASE_OWNER_URL="postgresql+asyncpg://sentinel:${POSTGRES_PASSWORD}@postgres:5432/sentinel" \
  ${REGISTRY:-ghcr.io/alzywelzy}/sentinel-api:${SENTINEL_VERSION} alembic upgrade head
```

Check: `docker stack services sentinel` shows every service at its replica
count (the first pull takes a few minutes), and `https://<APP_HOST>/login` loads. Sign up with the
address in `SUPERADMIN_EMAILS`; the admin panel appears in the sidebar.

Never deploy the stack under the name of a compose project on the same
host: volumes are named `<name>_<volume>` and would be shared.

## 6. Releases and automatic updates

A tag `vX.Y.Z` publishes `ghcr.io/alzywelzy/sentinel-{api,ingest,alerter,web,agent}`.
`autoupdate.sh` (cron every 15 minutes, in `/srv/sentinel`) waits until all
images of a newer version exist, takes a database dump, migrates, redeploys,
and rolls back to the previous version if the services don't settle within
3 minutes:

```sh
*/15 * * * * cd /srv/sentinel && ./autoupdate.sh
```

A release that needs a new setting waits, before migrating, until it's in
`prod.env`; `autoupdate.log` names it. **Upgrading to 0.10.0** needs
`CREDENTIALS_KEY` (`openssl rand -hex 32`, kept with your backups).

`touch autoupdate.pause` skips runs; `autoupdate.log` says what happened.
A release that fails to migrate, deploy or settle is rolled back and written
to `autoupdate.failed`, and isn't tried again until a newer one comes out
(delete the file to retry it). To roll back by hand: set `SENTINEL_VERSION` back in `prod.env` and deploy
again (migrations are additive, so the old version runs on the new schema).

## 7. Backups and restores

**Postgres** (accounts, organisations, rules, incidents, status pages: the
part that can't be rebuilt). The `backup` service dumps every night into the
`sentinel_pg-backups` volume, keeps `BACKUP_KEEP_DAYS` (7), and **restores
each dump into a scratch database** (`restore-check.sh`) to prove it loads
and has the schema and data. A dump that fails is renamed `.unrestorable`
and logged:

```sh
docker service logs sentinel_backup --since 24h | grep -E "backup|restore check"
```

Restore for real (stop writers first so nothing changes underneath):

```sh
docker service scale sentinel_api=0 sentinel_ingest=0 sentinel_alerter=0 sentinel_jobs=0
docker exec -i "$(docker ps -qf name=sentinel_postgres)" \
  pg_restore -U sentinel -d sentinel --clean --if-exists < sentinel-YYYYmmdd-HHMM.dump
docker stack deploy -c stack.yml $([ -f stack.override.yml ] && echo -c stack.override.yml) \
  --with-registry-auth sentinel   # scales back up (after the exports in step 5)
```

**IPDR evidence** (ClickHouse): `clickhouse-backup.sh` takes a full backup on
Sundays and an incremental on top of it the other days, keeps two full
chains in the `sentinel_clickhouse-backups` volume, and restores each new
backup into a scratch database to compare row counts:

```sh
15 2 * * * cd /srv/sentinel && ./clickhouse-backup.sh >>clickhouse-backup.log 2>&1
```

Restore for real: `RESTORE DATABASE sentinel FROM Disk('backups', 'incr-YYYYMMDD')`
(it follows the chain to its full backup) with ingest scaled to 0, then
"Re-check the last 30 days of evidence" under IPDR › Audit and seals.

**Metrics** (VictoriaMetrics raw and long-term): `vm-backup.sh` takes an
instant snapshot of each and copies it with `vmbackup`:

```sh
15 3 * * * /srv/sentinel/vm-backup.sh backup      # into /srv/sentinel-backups/vm/<date>
```

Restore: `docker service scale sentinel_victoriametrics=0 sentinel_victoriametrics-long=0`,
`./vm-backup.sh restore <date>`, then deploy again. Logs and traces age out
by retention and aren't backed up.

**Off the host:** copy `/var/lib/docker/volumes/sentinel_pg-backups` and
`/srv/sentinel-backups` somewhere else nightly (restic or rclone to object
storage). A backup on the same disk isn't one.

**Test the whole restore** once a quarter on a scratch VM: deploy the stack
there, restore the latest Postgres dump and metrics backup, sign in, and
check a server's charts reach back to before the backup.

## 8. Monitor Sentinel

- Install the agent on the Sentinel host itself, in your own organisation,
  with the recommended rules plus `process_down` rules for `postgres`,
  `victoria-metrics` and `caddy`.
- Add uptime checks for `https://<APP_HOST>/login`,
  `https://<INGEST_HOST>/healthz` and the TLS certificate.
- A monitor can't report its own death: use one external uptime service
  (any free one) on `https://<APP_HOST>/api/healthz`, alerting to
  a phone.

## 9. Moving domains

Set the new hostnames in `prod.env`, add DNS, deploy, and keep the old names
serving until agents have fetched the new ingest URL (within 2 minutes of
their next config refresh; an hour to be safe).

## 10. Secret rotation

| Secret | How |
|---|---|
| `AUTH_SECRET` | Move it to `AUTH_SECRET_PREVIOUS`, set a new one, deploy; clear the previous a day later |
| `CREDENTIALS_KEY` | Not rotated in place: SNMP credentials sealed with the old key can't be read with a new one. To change it, note each credential, set the new key, deploy, and enter them again under Network › Credentials |
| `ACK_SIGNING_SECRET` | Change and deploy: acknowledge links in old emails stop working |
| `WEBHOOK_SIGNING_SECRET` | Change, deploy, tell webhook customers the new value |
| Database passwords | `ALTER ROLE … PASSWORD` in Postgres, update `prod.env`, deploy |
| SMTP, Turnstile, VAPID | Change at the provider, update `prod.env`, deploy (new VAPID keys mean browsers subscribe again) |

## 11. More nodes

One node carries a few hundred servers. A second one adds room and keeps
the app answering while either node restarts; the stores (Postgres, Redis,
VictoriaMetrics, VictoriaLogs, Tempo, ClickHouse and the backups) stay on
the node labelled `sentinel.db`, so that node remains the one that has to
be up.

1. Make the new machine reachable from the first on the private network
   (Swarm uses TCP 2377, TCP and UDP 7946, and UDP 4789 between nodes;
   keep them closed to the internet) and install the same Docker Engine.
2. Check the first node's address: `docker node inspect self --format
   '{{.ManagerStatus.Addr}}'`. If it says `127.0.0.1:2377`, nothing can
   join (a joined node gets that address for the manager, and service
   names on the other node stop resolving), and `docker swarm init
   --force-new-cluster --advertise-addr` does not change it. Recreate the
   swarm instead; the volumes stay, and everything else comes back with
   the deploy (the app is offline for a minute or two):

   ```sh
   # take a dump first (section 7)
   docker swarm leave --force
   docker swarm init --advertise-addr <private IP>
   docker node update --label-add sentinel.db=true "$(docker node ls -q)"
   # then deploy as in section 5
   ```

3. On the first node, `docker swarm join-token worker`; run the printed
   `docker swarm join …` on the new one.
4. Check the nodes reach each other: a throwaway service on the new node
   should answer a container on the first node over the overlay network.
   On the first node:

   ```sh
   docker service create --name nettest --constraint node.hostname==<new node> \
     --network sentinel_backend traefik/whoami
   docker run --rm --network sentinel_backend busybox wget -qO- http://nettest/
   docker service rm nettest
   ```
5. The services with two replicas (web, api, ingest, alerter, Caddy behind
   a tunnel, cloudflared) spread over both nodes as their tasks are
   replaced, one at a time; `docker service update --force
   sentinel_<name>` spreads one right away.

The new node needs no files from `/srv/sentinel`: autoupdate and the
backups run on the first node only, which must be the `sentinel.db` node
(they reach Postgres and ClickHouse with `docker exec`, and the
VictoriaMetrics volumes directly). Serving directly (no tunnel), DNS
points at the first node and Caddy stays there.

## Scheduled jobs on the server

`/etc/cron.d/sentinel` (put `/snap/bin` on `PATH` for `gcloud`):

```
*/15 * * * * root cd /srv/sentinel && ./autoupdate.sh >/dev/null 2>&1
30 2 * * *   root cd /srv/sentinel && ./clickhouse-backup.sh >>clickhouse-backup.log 2>&1
15 3 * * *   root cd /srv/sentinel && ./vm-backup.sh backup >>vm-backup.log 2>&1
45 4 * * *   root /srv/sentinel/offsite-backup.sh gs://<bucket> >>/srv/sentinel/offsite-backup.log 2>&1
```

The scripts must be executable (`chmod 755 *.sh postgres/*.sh`). `offsite-backup.sh` copies the Postgres, ClickHouse and VictoriaMetrics backups to a Cloud Storage bucket with a 30-day delete rule. The VM needs the `storage-rw` scope, and its service account needs `roles/storage.objectAdmin` on that bucket only.
