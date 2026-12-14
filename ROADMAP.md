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
| Terraform Registry listing | Repository secrets `TF_GPG_PRIVATE_KEY` and `TF_GPG_PASSPHRASE`, then publish `alzywelzy/sentinel` on the Registry; releases come from `terraform-v*` tags |

## Done

- **Uptime checks from three regions:** probe VMs in europe-west1, us-central1 and asia-southeast1. A check alerts when two regions agree.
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
- **Phones:** the incident list, on-call and status pages are laid out for small screens, and `/now` is an at-a-glance view (also a shortcut on the installed app).
- **A one-command trial:** `deploy/quickstart/quickstart.sh` runs everything on one machine from the published images, on one port with no domain, with email in Mailpit (DEPLOYMENT.md, "Try it"). CI starts it, signs up and removes it.

## Next

1. **IPDR on real gear:** a FortiGate and Arista switches sending to a real collector, then a review of the export format with whoever will receive it.
2. **Google and GitHub sign-in**, optional per installation (each operator registers their own OAuth apps).

## Later

1. **Scale out (the hosted instance):** a second Swarm node, Postgres with a replica or Cloud SQL, and ClickHouse on its own disk. Do this when the server stays above 60% CPU or memory.
2. **More probe regions:** add them where customers are (South America, Africa, Australia).
