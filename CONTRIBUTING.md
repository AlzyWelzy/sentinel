# Contributing to Sentinel

Thanks for helping. Sentinel is free and open source under the
[GNU AGPL v3](LICENSE), and contributions of every size are welcome: bug
reports, fixes, docs, vendor profiles for network devices, notification
providers and features.

## Before you start

- **Questions and ideas:** [Discussions](https://github.com/AlzyWelzy/sentinel/discussions).
- **Bugs:** [open an issue](https://github.com/AlzyWelzy/sentinel/issues/new/choose)
  with the version, what you did, and what happened.
- **Security problems:** report them privately, never in an issue. See
  [SECURITY.md](SECURITY.md#reporting-a-vulnerability).
- **Bigger changes** (a new rule kind, a new service, a schema change):
  open an issue or discussion first, so we agree on the shape before you
  write it.

Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

## The development stack

You need Docker, Go (see `go.mod`), Python with [uv](https://docs.astral.sh/uv/),
and Node.js 24.

```sh
make up                       # Postgres, Redis, VictoriaMetrics, VictoriaLogs, Tempo,
                              # ClickHouse, Mailpit, the API, ingest, alerter and jobs
cd web && npm ci && npm run dev   # the web app on http://localhost:3000
```

The dev compose project is `beyond-dev`, with host ports offset by 10 from
the usual ones: Postgres 5442, Redis 6389, the API 8010, ingest 8090 and
Mailpit (the inbox for every email the stack sends) on
http://localhost:8035.

To try it end to end: sign up at :3000, confirm from Mailpit, install the
agent from "Add server", then `docker stop beyond-dev-ingest-1` for four
minutes and watch the "not reporting" and recovery emails arrive.

## Checks

Run these before opening a pull request. CI runs the same ones.

```sh
make lint                     # gofmt + go vet, ruff + ty, Prettier + ESLint + tsc
go test ./...                 # Go: agent, ingest, alerter, netmon, proto
cd api && uv run pytest       # API tests (need the dev stack running and migrated)
cd web && npm run build && npm test
```

- After changing the API, run `cd web && npm run api` to regenerate the
  typed client. CI fails if it's stale.
- A schema change is a new Alembic migration in `api/migrations/versions/`
  with a working downgrade. Tables holding an organisation's data get row
  level security like the others.
- Tests that change a setting should read it back, not trust the response.
- Don't run the API tests and `make e2e` at the same time: they sign up
  accounts from the same address and trip the sign-up rate limit.

## Style

- **Python** (`api/`): uv, ruff and ty.
- **Go:** `gofmt` and `go vet`.
- **Web** (`web/`): strict TypeScript, ESLint and Prettier. UI follows
  [DESIGN.md](DESIGN.md): calm and precise, neutral surfaces, Inter in
  sentence case, colour only for status.
- **Words in the product** are plain and specific: an alert says what
  failed ("/var 94.6% used, 386.0 GB free"), not that something happened.
- **Text from monitored servers** (hostnames, log lines, process names) is
  untrusted. Escape it for wherever it goes: HTML, PDF, Slack, Discord, CSV.

## Commits and pull requests

- Conventional subjects that describe behaviour in plain language, for
  example `fix(alerter): a recovery names the plugin that failed`. Agent
  changes end with `; agent X.Y.Z`.
- One topic per pull request, with tests for what changed. Fill in the
  pull request template, including how you tested it.
- Network fixtures recorded from real devices (`netmon/testdata/walks`)
  must be anonymised with `netmon/testdata/anonymise.py`, and read through
  before committing: the repository is public.
- Never commit credentials, tokens or customer data.

## Licence of contributions

Sentinel is licensed under the GNU Affero General Public License v3.0 only
(`AGPL-3.0-only`). By opening a pull request you agree that your
contribution is licensed under the same terms, and that you have the right
to submit it.
