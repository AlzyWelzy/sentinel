# Sentinel roadmap

What's done, what's waiting on an account or a key, and what to build next.
Sentinel is free and open source: ideas and pull requests are welcome (see
[CONTRIBUTING.md](CONTRIBUTING.md)), and nothing here will ever be a paid feature.

## Built, and on when you add a key

Each of these is built and tested, and stays off until its setting is in `prod.env` (on any installation):

| Feature | Turn it on with |
|---|---|
| Bounces and complaints from Resend | `RESEND_WEBHOOK_SECRET`; webhook `https://<APP_HOST>/api/webhooks/resend` with `email.bounced` and `email.complained` |
| AI incident summaries | `ANTHROPIC_API_KEY` |
| Customers' status pages on their own domains | `CF_API_TOKEN` with SSL and Certificates Edit; Cloudflare for SaaS with fallback origin such as `sentinel-customers.example.com` (or Caddy's on-demand TLS without Cloudflare: nothing to add) |
| Sign in with Google or GitHub | `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET`; redirect URI `https://<APP_HOST>/api/auth/oauth/<google\|github>/callback` (DEPLOYMENT.md) |
| Terraform Registry listing | Repository secrets `TF_GPG_PRIVATE_KEY` and `TF_GPG_PASSPHRASE`, then publish `alzywelzy/sentinel` on the Registry; releases come from `terraform-v*` tags |

## Done

- **Uptime checks from five regions:** probe VMs in europe-west1, us-central1, asia-southeast1, asia-northeast1 and australia-southeast1. A check alerts when two regions agree.
- **Two nodes (the hosted instance):** a second Swarm node in another zone runs half of the web, API, ingest, alerter, Caddy and tunnel replicas; the stores stay on the first (DEPLOYMENT.md, "More nodes").
- **Sentinel watches itself:** probe checks on the app, ingest and downloads, plus a Google Cloud Monitoring check that emails the owner if Sentinel can't alert.
- **Backups off the server:** a nightly copy to Cloud Storage, kept 30 days.
- **Dependency suggestions:** Insights finds servers that go quiet together and offers to set the dependency.
- **Installable app:** Sentinel installs on phones and computers, and alerts arrive as notifications with Acknowledge on them.
- **Developer access:** API reference at `/api/docs`, and a Terraform provider (tested against production with OpenTofu).
- **Browser checks from Chrome Recorder:** checks import a Chrome DevTools Recorder export.
- **Notifiers:** Microsoft 365 through Graph, Apprise and Nostr, making 103 notification providers.
- **Access reviews and policies:** access reviews in Settings, and the operating policies in `docs/policies.md`.
- **Calm emails:** alerts, grouped outages, account emails, digests and reports share one layout in the app's style, with dark mode.
- **Open source:** AGPL-3.0, contributing guide, code of conduct, issue and pull request templates, private vulnerability reports, and a self-hosting setup that runs with or without Cloudflare. Plans and billing are gone: everything is free.
- **Status page updates and subscriptions:** post incident and maintenance updates from the app, and let visitors subscribe by email. Each address is confirmed first, and every email has an unsubscribe link.
- **Google and GitHub sign-in:** optional per installation (each operator registers their own OAuth apps), with linking and unlinking under Your account.
- **Phones:** the incident list, on-call and status pages are laid out for small screens, and `/now` is an at-a-glance view (also a shortcut on the installed app).
- **Installers on real machines:** fresh Ubuntu, Windows Server and FreeBSD VMs with real nginx, PostgreSQL, MySQL, Redis and Docker; autoconfig sets them all up, and Windows ships its Event Log from the start.
- **A one-command trial:** `deploy/quickstart/quickstart.sh` runs everything on one machine from the published images, on one port with no domain, with email in Mailpit (DEPLOYMENT.md, "Try it"). CI starts it, signs up and removes it.

## Next

1. **IPDR on real gear:** a FortiGate and Arista switches sending to a real collector, then a review of the export format with whoever will receive it.

## Later

1. **Scale out the stores (the hosted instance):** Postgres with a replica or Cloud SQL, and ClickHouse on its own disk, so the data node is no longer the one that must stay up. Do this when the server stays above 60% CPU or memory.
2. **More probe regions:** add them where people use it (South America, Africa).
