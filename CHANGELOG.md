# Changelog

Sentinel's releases. Agent versions are separate (`agent/VERSION`) and noted
where they change.

## 0.15.1, 2026-12-14

Agent 0.13.2.

### Fixed

- **Installing again on Windows over a running agent works:** the copy
  failed with "the file is being used by another process", because the
  service's process outlives Stop-Service for a moment and the watchdog
  task can start it again; the installer now ends what runs from the file
  and retries for up to 30 seconds.
- **No 502 while a release rolls out:** Caddy retries a refused
  connection for up to five seconds, so a request that reaches a replica
  Swarm is just replacing goes to the other one (a two-node deploy showed
  one 502 in 150 health checks before).
- **A change to Postgres's init script can't stop deploys:** its Swarm
  config is named by its content like the others (`INIT_ROLES`, set by
  autoupdate and in DEPLOYMENT.md); before, any edit made `docker stack
  deploy` fail. The first deploy with this restarts Postgres once.
- **A trial pinned to a release takes that release's files** (compose file,
  Caddyfile, script) instead of main's, falling back to main for releases
  from before the trial existed.
- **Uninstalling takes back what autoconfig set up:** the status pages it
  wrote for nginx or Apache, Apache's status module if it turned it on, and
  the PostgreSQL role and MySQL user it created (never ones that existed
  before; PostgreSQL also keeps a role that has since come to own
  something). Autoconfig records these in `/etc/sentinel/.autoconfig-made`;
  `sentinel-agent autoconfig --undo` runs from `install.sh --uninstall`
  (not with `--keep-config`).
- **A MySQL user named `sentinel` that someone already had is left alone:**
  autoconfig used to set a new password on it, breaking whatever used it.
- **IPDR refuses a role without access before reading the request:** a
  read-only member gets 403 rather than a 422 listing the fields.
- **nginx installed but not running** is set up once it runs (autoconfig
  used to count it as tried during the install and never look again).
- **A sign-in cookie planted from a sibling subdomain can't hand over a
  Google or GitHub sign-in:** the callback parks the signed-in user under a
  fresh secret it makes (`pg_oauth_done`), not the long-lived browser
  cookie someone else could have set, and that fresh one gets the full ten
  minutes to finish.
- **Signing up first with someone else's address no longer keeps a way
  in:** signing up again with an address that was never confirmed used to
  send a new link but keep the first sign-up's password, so a squatter could
  sign in once the owner confirmed. Each confirmation link now carries the
  password chosen with it (resending keeps the latest), and following it
  sets that password. Migration 0046 adds `auth_tokens.password_hash`.
- **Signing in can't send you to another site:** a `next` address with a
  tab, newline or other control character (`/<tab>/evil.example.com`, which
  browsers read as `//evil.example.com`) is dropped by the API and the web
  app, and the password sign-in page now refuses `/\evil` too.
- **A long stay at Google or GitHub still finishes:** the callback renews
  the sign-in cookie, so the time to finish (and type a two-factor code)
  no longer runs out ten minutes after starting.
- **Accounts made with a provider are told to set a password** when
  deleting the account, turning off two-factor, renewing recovery codes or
  changing the password asks for one (409 `no_password`), instead of "your
  password isn't right"; Your account offers the link to set one there.
- **Password guesses don't lock out an account that has no password:** they
  could never succeed, and the lock kept its owner from signing in with
  their provider when two-factor was on.
- **Closed sign-up still lets invited people sign up with a provider:** with
  `SIGNUP_ENABLED=false`, a verified provider address that has a live
  invitation may make its account.
- **An unconfirmed account with your address points you to a password
  reset**, not the confirmation link, so a password someone else chose for
  it stops working.
- **The agent finds packaged tools on the BSDs:** FreeBSD's service(8) and
  cron start the agent and its hourly update with a PATH that leaves out
  `/usr/local`, so sudo, psql and mysql in `/usr/local/bin` (NetBSD:
  `/usr/pkg`) weren't found: SMART through sudo failed, and every
  hourly update tried to install sudo again. The agent now adds those
  directories to its PATH.
- **Autoconfig no longer hangs an install at a hidden PostgreSQL password
  prompt:** where local logins need a password (OpenBSD's default, hardened
  servers), psql asked for one on the installer's terminal and waited
  forever. It never prompts now (`-w`, its own session, 30 s limit) and says
  what failed.
- **Autoconfig's PostgreSQL setup checks the agent can actually log in**
  before writing `postgres.conf`: where `pg_hba.conf` wants a password for
  the agent's role, it says which line to add instead of leaving a plugin
  that fails every minute.
- **Autoconfig finds PostgreSQL by its socket:** a cluster on another port
  (Debian's second cluster, 5433) is set up with that port, the server's own
  user is the socket's owner (`_postgresql` on OpenBSD, `pgsql` on NetBSD,
  not only `postgres`), and PostgreSQL older than 10 is reported as too old
  without leaving a half-made role behind.
- **A database server that isn't running yet is looked at again:** a psql or
  mysql client with no local server (an app server using a remote database),
  or a server stopped during the install, no longer marks PostgreSQL or MySQL
  as tried for good; the hourly run sets it up once its socket appears.
  Redis's config is also read from NetBSD's `/usr/pkg/etc/redis.conf`.
- **Autoconfig can't leave nginx unable to start:** `nginx -t` doesn't bind
  ports, so a status page on a 127.0.0.1:8899 another program held passed
  the test, failed the reload quietly, and stopped nginx at its next restart.
  The port is checked first, and a status page that doesn't answer after the
  reload is removed again.
- **Autoconfig only adds nginx's status page where nginx reads it:** a
  commented-out `include conf.d/*.conf`, or an include of one file or of
  other names, no longer counts as including conf.d.
- **A journal line's own level is read more carefully:** text inside a quoted
  value (`msg="… level=error" level=info`) no longer sets it, nor do config
  dumps (`loglevel=debug`) or prose ("Battery level: critical"); pino and
  bunyan's numeric levels (`"level":50`) count, and a value cut off at the
  300-byte head isn't guessed from its first letters.
- **A slow browser start no longer turns Chromium's sandbox off for good:**
  two starts that timed out (a loaded machine) made browser checks fall back
  to running without the sandbox and keep doing so until the agent
  restarted. Only a sandboxed start that Chromium refuses (it exits, as
  under Ubuntu 24.04's AppArmor) leads there now.
- **`install.sh --traps` works when run without root:** the script re-runs
  itself through sudo or doas and dropped `--traps`, `--evidence` and
  `--no-traps` on the way, so the agent couldn't bind UDP 162 or syslog's
  514/601. A CI check (`deploy/testing/installer-elevate-check.sh`) now
  checks every option reaches the root run.
- **Installing again on Windows without `-NoAutoconfig` turns autoconfig
  back on,** as `install.sh` does; it stayed off after an earlier
  `-NoAutoconfig`. The Windows installer check now covers a reinstall.
- **Trial: a second folder no longer breaks the first.** The trial's
  Compose project name is fixed, so `quickstart.sh` started from another
  folder (or `curl | sh` from another directory) took over the running
  trial's containers with new passwords and stopped at a failed migration.
  It now refuses, naming the folder whose trial runs, and also when an
  earlier trial's data is still in Docker after `--down`.
- **Trial: never writes into a folder with other files.** `--dir` pointing
  at a folder with files of its own (a `postgres/` folder was replaced) is
  refused unless it's the trial's own.
- **Trial: a port already in use is caught before pulling,** and the old
  port is kept, instead of Docker failing halfway with the trial stopped.
- **Trial: option values checked.** `--port` takes 1 to 65535, `--opt=`
  with nothing after it is an error, a bare IPv6 `--host` goes in brackets
  in the URLs, and `--host` with a port says to use `--port`.
- **Trial: a first start on a disk with less than 5 GB free for Docker
  stops** before pulling (where Docker's folder is on the machine), and a
  later run warns.
- **Trial: the closing "Update" line** says how to move on from a release
  picked with `--version`, which re-running alone keeps.
- **Container logs are capped** (json-file, 5 × 10 MB) for every service of
  the production stack, the trial and the dev stack. They grew until the
  disk filled, and the stores are never recreated to clear them.
- **autoupdate.sh: a failed deploy rolls back.** prod.env was left on the
  new version with the old one running, and later runs saw nothing to do.
- **autoupdate.sh: Swarm's own rollback counts as not settled.** A service
  that Swarm rolled back looked healthy and the update was logged as live;
  every running Sentinel task must now run the new version.
- **autoupdate.sh: a failed pre-update dump stays put** with the current
  stack files, instead of leaving an empty dump and the new release's files.
- **autoupdate.sh: a release that failed isn't retried every run**
  (`autoupdate.failed`; delete it to retry), which took a database dump
  each time; the five newest pre-update dumps are kept.
- **autoupdate.sh: rollback restores `clickhouse/` and `stack.direct.yml`**
  too, and settings required by `stack.override.yml` are checked like
  `stack.yml`'s.
- **DEPLOYMENT.md:** the first deploy waits for Postgres before migrating
  (the migration failed on a fresh server), uses `REGISTRY`, and says how
  to set `SENTINEL_VERSION` and `AGENT_VERSION` (the example was 0.10.2);
  the node-to-node check in "More nodes" has runnable commands, and
  autoupdate and backups must run on the `sentinel.db` node. The env file
  is `prod.env` everywhere (the example and stack.yml said
  `production.env`).

## 0.15.0, 2026-12-14

### Added

- **Try Sentinel with one command:** `deploy/quickstart/quickstart.sh`
  (`curl -fsSL …/deploy/quickstart/quickstart.sh | sh`) runs the published
  images with plain `docker compose` on one machine: secrets generated into
  `.env`, migrations, one Caddy port for the app, API, ingest and downloads,
  and Mailpit at `/mailpit` for the emails. `--host` lets agents on other
  machines report, `--admin-email` makes a superadmin, `--down` and `--purge`
  stop or remove it. For trying, not production (HTTP, no backups). A CI job
  runs it against the `latest` images.
- **Sign in with Google or GitHub**, off until an installation sets
  `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET` or
  `GITHUB_CLIENT_ID`/`GITHUB_CLIENT_SECRET` (redirect URI
  `<PUBLIC_APP_URL>/api/auth/oauth/<provider>/callback`). The authorization
  code flow with PKCE; the state is single use and bound to the browser.
  Only a verified address at the provider counts, and it joins an existing
  account only when that account's address is verified too. Two-factor
  sign-in still asks for its code, invitations carry through, and Your
  account lists, links and unlinks providers (never the last way in).
  Linking a provider to an existing account (from the account page, or by
  a matching verified address) emails the owner, with what to do if it
  wasn't them.
  Accounts made with a provider have no password until they ask for a link
  to set one. Migration 0045 adds `user_identities`, lets
  `users.password_hash` be empty, and adds the `sign_in_added` account
  email kind.

### Changed

- **Go dependencies are up to date** (Go 1.26.10, chromedp 0.24.8, cdproto
  0.161.5, pgx 5.13, go-redis 9.24, gopsutil 4.26.11, gRPC 1.85 and the
  others Dependabot proposed).
- **Real-browser checks work with the new chromedp (agent 0.13.1).** The
  check behaves as before: the same Chromium flags and proxy guard, the
  retry without the sandbox, the same metrics, steps and screenshot, and
  remote browsers through `browser_ws`. Chromium now talks to the agent over
  a pipe, so the agent no longer opens a local debugging port for it, except
  where the pipe can't work (a snap Chromium, as Ubuntu installs it): there it
  falls back to a loopback port, and to no sandbox where that's refused, and
  remembers what worked.
- **Web dependencies are up to date** (Next.js 16.5, ESLint 10, React Query
  5.108); TypeScript stays on 5 until the typed-client generator accepts 7.
- **Deployment grows to more nodes:** ClickHouse stays on the data node with
  the other stores, two-replica services (web, API, ingest, alerter, Caddy
  behind a tunnel, cloudflared) restart one task at a time and spread over
  the nodes, and DEPLOYMENT.md has "More nodes" (including moving a swarm
  set up on 127.0.0.1 to its private address).

### Fixed (found by installing on real machines)

- **Windows servers ship their Event Log from the start:** `install.ps1`
  runs autoconfig after registering (`-NoAutoconfig` opts out), so
  `logs.conf` reads System and Application without waiting for an update.
- **FreeBSD and the other BSDs (agent 0.13.1):** PostgreSQL monitoring is
  set up without `su` (whose options differ there); nginx's `conf.d` is
  found under `/usr/local/etc/nginx` and `/usr/pkg/etc/nginx`, and where
  there's none autoconfig says what to add (the guide shows it); the log
  message no longer mentions a journal the BSDs don't have.
- **Journal lines take the level they state** (`level=warn`,
  `"level":"error"`) instead of the journal's default info, and level badges
  in the log list stay round on wrapped lines.

## 0.14.1, 2026-12-13

- Migration 0044 drops the billing table (`billing_events`) and the tenant
  plan columns, now that 0.14.0 runs without them.

## 0.14.0, 2026-12-13

Sentinel is free and open source, under the GNU AGPL v3.

### Added

- **Licence and community:** `LICENSE` (AGPL-3.0-only), `CONTRIBUTING.md`,
  a code of conduct, issue and pull request templates, Dependabot, and
  private vulnerability reports (`SECURITY.md`).
- **Source links:** the site footer, the app's sidebar and status pages
  link to the source code (`/source`, from `SOURCE_URL`), as the AGPL asks
  of anything people use over a network.
- **Any installation:** the landing page, guide, terms and privacy policy
  show the instance's own hostnames, operator (`OPERATOR_NAME`) and contact
  (`CONTACT_EMAIL`, optional) instead of the hosted instance's.
- **Self-hosting without Cloudflare:** `deploy/stack.direct.yml` serves
  80/443 from Caddy with its own certificates. Copied to
  `stack.override.yml`, it survives updates: releases never replace that
  file, and `autoupdate.sh` applies it after `stack.yml`.

### Removed

- **Plans and billing:** Razorpay subscriptions, the Billing page, the
  superadmin plan setting and every plan limit (servers, checks, status
  pages, members, IPDR, history). The `RAZORPAY_*` settings are gone. The
  billing table and tenant plan columns stay, unused, for one release so a
  rollback to 0.13 still works; 0.14.1 drops them (migration 0044).

Releases 0.11 to 0.13 are described in the git log and `ROADMAP.md`.

## 0.10.0 (agent 0.10.0), 2026-11-20

Network monitoring, Proxmox VE and discovery, and edge cases found by
probing the running stack before going live. New deployments need
`CREDENTIALS_KEY` (see DEPLOYMENT.md).

### Added

- **Network monitoring.** Switches, firewalls and routers are polled over
  SNMP (v1, v2c, v3) by one of the organisation's servers at their site,
  and are first-class: not-reporting alerts, maintenance, dependencies,
  incidents and tags work for them. Vendor profiles (Arista EOS,
  FortiGate, Sophos SFOS, Aruba Instant On, TP-Link, generic) are detected
  automatically and tested against recordings of real devices: interfaces
  with live rates and errors, sensors, VPN tunnels, SD-WAN, HA, BGP and
  OSPF, inventory and LLDP neighbours. A Network section lists devices,
  shows each one's traffic, interfaces and neighbours, and manages SNMP
  credentials (encrypted at rest; never shown again).
- **SNMP traps.** The poller receives v1, v2c and v3 traps and informs
  from the devices it polls (their own community or user only) and sends
  them through its spool. FortiGate events and the standard BGP, OSPF,
  link and restart traps open and close alerts that name the tunnel, peer
  or unit; everything is listed on the device's Events. `install.sh
  --traps` lets the agent bind UDP 162 (systemd, OpenRC); otherwise it
  listens on 1162.
- **Per-customer contacts.** A contact limited to a tag gets alerts for
  that tag's servers and devices only.
- **Reminders, affected hosts and site incidents.** Unacknowledged
  incidents are re-sent every 4 hours (an organisation setting). A "not
  reporting" alert names the hosts behind it that are quiet too. Five or
  more servers behind one public IP (or devices behind one poller) going
  quiet within 15 minutes become one site incident that resolves when they
  all report again.
- **Topology from LLDP.** Mark the core switches and every device's
  upstream is worked out from the cabling, so a failed switch is one
  alert and the devices behind it are affected; a device without an
  upstream depends on the server that polls it. Network › Topology draws
  it.
- **Servers on switch ports.** The agent reports its NICs' hardware
  addresses (including a bonded port's own), so a switch that sees a
  server's NIC over LLDP shows it on that port, the server's settings say
  where it's cabled, and the server depends on that switch: a failed
  top-of-rack switch is one alert. Not for servers cabled to two switches,
  or a poller on its own switch.
- **Network alert rules:** interface down (only ports that were up in the
  last day), utilisation, errors, LAG member down, reboots, and each
  vendor profile's alerts (BGP, VPN, SD-WAN, sensors, optics, HA). They
  arrive with the first device. A device that stops answering is
  "unreachable", with the reason the poller saw.
- **95th-percentile bandwidth** per customer or service: tag ports, pick a
  month (in the organisation's timezone), see the billable rate, totals
  and data coverage, and download a CSV.
- **Proxmox VE clusters** through the API with a read-only token: nodes,
  VMs, containers, storage and quorum, with alerts for an offline node,
  lost quorum, a stopped guest, node CPU and memory, and full storage.
- **Discovery:** scan a private range (up to /22) from one of your servers
  for devices answering SNMP, see what each is, and add the ones you pick.
  The day's scans are listed to reopen; a scan can be cancelled, and one
  the server never starts (10 minutes) or stops reporting (2 minutes) ends
  with the reason instead of holding one of the three slots all day. Only
  RFC 1918 and 100.64/10 ranges are accepted.

- **Sentinel's own outage doesn't page everyone.** When no server anywhere
  has reported for 90 seconds, and just before that servers in at least
  three organisations were reporting, "not reporting" alerts hold until data
  arrives again, and the alerter logs an error. One organisation's outage
  (servers behind one NAT) still alerts.
- **Server diagnosis on the server page:** never reported, silent, an agent
  that's behind, plugin problems, and a clock running fast (its samples are
  discarded), each with how to fix it. The diagnosis existed in the API but
  wasn't shown.
- **Two-factor recovery codes.** Turning on two-factor sign-in now gives ten
  single-use recovery codes (stored hashed); each works in place of an
  authenticator code to sign in or turn two-factor off, and they can be
  renewed. Superadmins can reset two-factor for someone who lost both
  (audited, ends their sessions). Before, a lost phone locked the account
  for good.

- **LVM storage as disks** (agent): volume groups and thin pools have no
  filesystem, so Proxmox SAN and local-lvm storage was invisible. They're
  reported under `lvm:<vg>` and `lvm:<vg>/<pool>`, in disk lists and disk
  alerts. A group holding mounted or swap volumes (a standard LVM install)
  isn't reported as full, an inactive pool isn't reported as empty, and
  older lvm2 releases work. Set up by `enable-hardware`, and on existing
  servers by the hourly check. A recommended rule warns when a thin pool's
  metadata passes 80% (a full one stops the pool).
- **New alert email design:** a status band with a plain-English lead, the
  facts, the detail and big buttons, in Sentinel's colours. Times show in
  the organisation's timezone (Organisation › Digest timezone) and are the
  moment of the event, not of a retried send. Escalations say for how long
  nobody has acknowledged.
- **Custom-metric alerts say which series fired** (for example
  `pool=pve/data 91.2`), worst first, like disk and plugin alerts.
- **End-to-end checks in the repo** (`e2e/`, `make e2e`): the 41-step
  browser journey, the extras, the network UI, live network, Proxmox and
  discovery runs against simulated devices, and the API access matrix.
  They lived in a scratch folder before and were lost once.

### Fixed

- **Saves that failed silently:** a change the database refused when it was
  saved (a constraint, a missing column grant) answered 200 with nothing
  saved, because the audit log's savepoint swallowed the error. Such a
  request now fails.
- **Autoupdate and new settings:** a release whose stack needs a setting
  missing from `prod.env` (0.10.0: `CREDENTIALS_KEY`) used to fail to
  deploy and roll back on every run. It now waits, before migrating, and
  logs which setting to add.
- **Big devices:** a poll larger than ingest's per-request limit is split
  into several batches instead of being dropped.
- **Next.js 16.4.6:** 16.4.4 had a moderate cache-leak advisory
  (GHSA-mfr8-8qww-v76h, GHSA-vc7v-qv4w-wrv8).
- **Alert email footer** still pointed at "the console", which Sentinel
  doesn't have.
- **Docker install command didn't work:** it pulls
  `sentinel-agent:latest`, which releases never published. Releases now tag
  every image `:latest` too, and the agent image with the agent's version
  (production's `AGENT_IMAGE` uses `AGENT_VERSION`, which differs from the
  release number). Autoupdate waits for the web and agent images as well,
  so a slow web build no longer fails a deploy and rolls it back.
- **Install command failed on servers without sudo:** it was
  `curl … | sudo sh`, and many root shells have no sudo. It's
  `curl … | sh` now: as root it installs directly, otherwise the installer
  re-runs itself through sudo or doas. Cloud-init user data falls back to
  wget when curl is missing.
- An incident's delivery list answered an empty list for an incident that
  doesn't exist or belongs to another organisation; it's 404 now, like
  every other incident route.

- **Signed out during a deploy:** while the API restarted, the web app
  treated a failed session refresh as signing out. Only a refusal does now;
  a proxy error or dropped connection is retried for about 30 seconds.
- **On-call:** a daily or weekly rotation kept handing off at the same UTC
  time, so a 09:00 handoff moved to 08:00 or 10:00 when the clocks changed.
  Whole-day shifts keep their local time (the alerter and the API agree).
- **Recommended rules** were added only when the dashboard first opened, so
  an organisation used only through the API or Terraform had no "not
  reporting" rule. The jobs service now adds them to any organisation
  without them.
- **NaN and Infinity** in a request were accepted: a rule with a NaN
  threshold was saved and could never fire, and Infinity failed some
  requests. Every JSON body is checked; they get 422.
- **Agent:** one NaN or infinite value (a Prometheus summary with no
  observations, a script dividing by zero) made the whole batch fail to
  spool, so the server sent no metrics while it lasted. Those values are
  dropped; the rest arrive.
- **Charts and reports** failed when a metric was a ratio over zero
  (VictoriaMetrics returns +Inf, which JSON can't carry); those points are
  gaps now.
- **Webhooks and probe checks** also refuse NAT64 addresses that reach a
  private IPv4 address, and the alerter's webhook guard matches the probes'
  (reserved and benchmarking ranges).
- **Custom rule label values** are capped at 200 characters.
- **Server diagnosis** called an agent newer than the offered version
  "behind".
- **Superadmin panel:** the organisation list shows newest first after the
  busiest, and says when it's showing only the first 100.
- **Agent:** a server removed in Sentinel (or whose organisation is
  suspended) backed its agent off to nothing: it re-sent up to 24 h of spool
  every 30 seconds for ever. It now waits 1, 2, 4 … up to 30 minutes between
  tries, keeps the data, and resumes at once when accepted again.
- **PDF reports** failed for a server whose name looked like markup
  (ReportLab parsed it, and its `<img>` could load files). Every name in a
  report is escaped. Download filenames are ASCII, so a non-Latin hostname
  no longer fails the download.
- **Summary CSV:** names starting with `=`, `+`, `-` or `@` are written so
  spreadsheets show them as text instead of running them as formulas.
- **Email:** bodies are quoted-printable and subjects folded, so a long log
  line or a long non-ASCII subject can't exceed SMTP's line limit.
- **Slack and Discord:** alert text is escaped and Discord mentions are off,
  so a log line with `<!channel>` or `@everyone` can't ping everyone.
- **Discord, Telegram, Teams:** long or multi-byte text is cut to each
  service's limit on a character boundary. Before, such alerts were refused
  (Telegram has a 4096 limit; Discord refused a cut mid-character) and the
  refusal counted as permanent, so the alert was lost.
- **Ingest** refuses hostnames with control characters or over 253
  characters at registration (a NUL failed with 500) and cleans the other
  fields agents report.
- **API:** names and titles of only spaces are refused everywhere; text with
  a NUL character gets 422 instead of 500; passwords that are all spaces or
  one or two repeated characters are refused.
- **Web:** long hostnames wrap or truncate instead of widening pages on
  phones; the logo showed blank on phones; a missing item or mistyped link
  shows a clear page with a way back instead of a raw validation error; a
  branded 404 page.

## 0.9.0 (agent 0.9.0), 2026-11-02

The first release of Sentinel as a product of its own, at
sentinel.rajpoot.app. It started from a copy of Pulsegrid v0.8.27 (agent
0.8.11); everything that depended on the original console is replaced or
removed.

### Added

- **Accounts.** Sign-up with email and password (argon2id), confirmed by an
  emailed link; sign-in with optional TOTP; 10-minute access tokens and a
  refresh token that rotates on every use (reuse ends the session);
  password reset and change; signed-in browsers you can sign out; lockout
  after failed sign-ins; rate limits; Cloudflare Turnstile on sign-up and
  reset.
- **Organisations.** Create several, rename, delete. Owner, admin, member
  and read-only roles; emailed invitations; members' emails become alert
  contacts; incidents can be assigned to a member.
- **Superadmins** (`SUPERADMIN_EMAILS`): suspend, resume and delete
  organisations, disable users, run the agent rollout, and work inside an
  organisation through an audited, time-limited, read-only-by-default
  impersonation.
- **The web app** (`web/`, Next.js): sign-in and onboarding with the install
  command, overview, servers (list and detail with time ranges), incidents
  with timeline, alert rules, uptime checks, maintenance, status pages
  (public pages rendered on the server), logs, APM, dashboards, reports,
  contacts, organisation and members, API tokens, audit log, account
  security, superadmin panel. Light and dark themes.
- **Agent uninstall:** `install.sh --uninstall [--keep-config]` and
  `install.ps1 -Uninstall [-KeepConfig]`.
- **Backups that are proven:** every nightly Postgres dump is restored into
  a scratch database and checked; `vm-backup.sh` backs up and restores
  VictoriaMetrics with `vmbackup`/`vmrestore`.
- On-call rotations with overrides, escalation steps, rule editing with a
  7-day preview and test alerts, quiet hours and minimum severity per
  contact, incident snooze and a list of every notification sent, server
  tags, dependencies, notes and allowed actions, insights.
- Incident merge, saved views and a fleet wall (TV mode).
- A public site: landing page, terms, privacy and a setup guide. The
  dashboard moved to `/overview`.
- Data export per organisation (JSON, secrets masked), ownership transfer,
  and deleting your own account.
- After confirming their email, invited people see their invitations
  before an organisation of their own is created.
- `ARCHITECTURE.md`, `SECURITY.md`, `DEPLOYMENT.md`.
- **A new design** for the whole web app and public site: Sentinel's own
  mark and violet-to-cyan colours, Geist type, a sidebar with icons in
  sections, sign-in pages with a brand panel, a landing page with a product
  preview, terminal-style command blocks, and refined cards, tables, charts,
  status pages and dark mode.
- **Installer tests on every platform** (`installers` workflow): the real
  `install.sh` on Linux, FreeBSD, OpenBSD and NetBSD and `install.ps1` on
  Windows install the agent, check it runs and sends metrics, uninstall it
  and check nothing is left. A stand-in API (`deploy/testing/installer-stub`)
  means no secrets are needed.

### Changed

- **Email** goes only through Sentinel's own SMTP settings, for alerts and
  account emails alike; account emails use the alert outbox's retries.
- A contact whose mail server refuses the recipient is marked undeliverable
  and stops receiving until it's verified again.
- Digests start after an organisation's first full day or week, not at
  sign-up.
- Time zones default to UTC (digests, reports, PDFs).
- **Ingest** (agent 0.9.0):
  - A push over the size limit gets 413 and the agent sends fewer batches
    instead of dropping them. Before, the body was cut off and answered 400,
    which agents treated as permanent: the data was deleted.
  - Each host token is rate-limited (429 with `Retry-After`).
  - Batches stamped more than 25 h ago or 10 minutes ahead are dropped.
  - The body limit is 32 MiB and 100,000 samples.
- VictoriaMetrics deduplicates samples on (series, timestamp), so a push
  that's retried after a lost response is stored once.
- The agent writes spool files atomically (temp file, fsync, rename) with
  unique names.
- Renamed to Sentinel: binaries (`sentinel-agent`), services, paths
  (`/etc/sentinel`, `/var/lib/sentinel`), metrics (`sentinel_*`), headers
  (`X-Sentinel-*`), database roles, images
  (`ghcr.io/alzywelzy/sentinel-*`).
- One public origin: the web app and the API (under `/api`) share
  `APP_HOST`; agent binaries are served by the API image.
- The dev stack runs as its own compose project (`beyond-dev`) on host
  ports offset by 10.

### Fixed (found by testing end to end)

- Agent binaries were unreachable behind `API_ROOT_PATH` (installs failed).
- Sign-in didn't survive a page reload in development (refresh cookie path).
- Status pages defaulted a server's public label to its hostname.
- Sign-in followed `next=` links to other sites.
- Form labels named every option of a select for screen readers.
- Some failed changes showed no error; now every failure is shown.
- Assigning an incident or snoozing it from a dropdown sent an empty value.
- The PDF report sent no servers, and the button worked before the report
  had loaded.
- The organisation export failed on numeric columns.
- A superadmin's impersonation ended on any page reload; leaving now ends it
  on the server too.
- Signing out returned the next sign-in to the page you left.
- The status page address field's pattern was invalid in current browsers.
- A server that reported only briefly was described as "no gaps" in its
  PDF report.

### Removed

- The console's identity (its JWT, JWKS settings, staff roles, view-as),
  the console mailer, `/internal/*` and its key, the Uptime Kuma external
  monitors, `CUSTOMERS_READ_ONLY`, the development auth bypass, and the
  console's deploy files.

### Verified

On the dev stack with a real agent: sign-up and the confirmation email
(Mailpit), install, then ingest stopped for 273 s. The "not reporting" email
arrived 251 s in (180 s rule + 60 s hold + one cycle). After ingest came
back the spool (8 batches) drained in 10 s, the recovery email went out, and
VictoriaMetrics had all 9 samples of the outage at their original times
(largest gap 31 s, no duplicates).
