import Link from "next/link";

import { Icon, type IconName } from "@/components/icons";
import { SiteFooter, SiteHeader } from "@/components/site";
import { instance } from "@/lib/instance";

// The example fleet in the first viewport. Names and readings are made up;
// the alert line is the exact form Sentinel's disk alerts take.
const FLEET: [string, string][] = [
  ["edge-proxy-01", "cpu 22% · mem 41% · disk 38%"],
  ["edge-proxy-02", "cpu 19% · mem 39% · disk 37%"],
  ["api-01", "cpu 47% · mem 63% · disk 52%"],
  ["api-02", "cpu 44% · mem 60% · disk 51%"],
  ["worker-01", "cpu 71% · mem 58% · disk 44%"],
  ["worker-02", "cpu 68% · mem 55% · disk 43%"],
  ["db-primary", "cpu 38% · mem 72% · disk 81%"],
  ["db-replica", "cpu 21% · mem 70% · disk 79%"],
  ["cache-01", "cpu 12% · mem 34% · disk 18%"],
  ["mail-relay", "cpu 6% · mem 22% · disk 30%"],
];
const FAILING = 6; // db-primary
const REASON = "/var/lib/postgresql 94.6% used, 386.0 GB free";

const OPEN: [string, string][] = [
  [
    "Use it here",
    "Create an account and start monitoring. Everything is included, for as many servers as you have.",
  ],
  [
    "Run your own",
    "One server with Docker runs the whole thing: web app, API, alerting, metrics, logs and backups that are restored to prove they work.",
  ],
  [
    "Change anything",
    "Add a vendor profile, a notifier or a rule kind. Contributions are welcome, and improvements stay open for everyone.",
  ],
];

const FEATURES: [IconName, string, string][] = [
  [
    "terminal",
    "Install",
    "One command on Linux, FreeBSD, OpenBSD, NetBSD, Windows or Docker. The agent runs unprivileged, finds Redis, nginx, Apache, PostgreSQL, MySQL, Docker, disks and logs, and updates itself.",
  ],
  [
    "database",
    "Hold on",
    "When the network drops, the agent keeps 24 hours of data on disk and sends it when it's back, stamped with the time it was measured.",
  ],
  [
    "rules",
    "Say what failed",
    "Thresholds, anomalies, forecasts, silence, services, processes, containers, log patterns. Every alert names the mount, plugin or check, with the numbers.",
  ],
  [
    "mail",
    "One email, not forty",
    "Servers that drop together go out as one email per person. Blips under a minute are held back. Flapping alerts quieten themselves.",
  ],
  [
    "network",
    "Switches too",
    "The same agent polls the switches, firewalls and Proxmox clusters at its site. LLDP shows which port each server is cabled to, so a dead switch is one alert.",
  ],
  [
    "globe",
    "From outside",
    "HTTP, TCP, certificate and DNS checks, with SLO targets and error budgets.",
  ],
  [
    "oncall",
    "Tell the right person",
    "Email, Slack, Teams, Discord, Telegram, PagerDuty, webhooks or push, with on-call rotations, escalation, quiet hours and maintenance windows.",
  ],
  [
    "status",
    "Show your customers",
    "Public status pages with 90 days of uptime and announcements, showing only the names you choose. PDF reports and weekly digests.",
  ],
  [
    "users",
    "Work as a team",
    "Organisations with owner, admin, member and read-only roles, an audit log of every change, and two-factor sign-in.",
  ],
];

function ExampleFleet() {
  return (
    <figure className="relative">
      <div className="overflow-hidden rounded-xl border border-line bg-panel shadow-[0_1px_2px_rgb(0_0_0/0.04),0_24px_48px_-24px_rgb(0_0_0/0.18)]">
        <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-3">
          <span className="text-sm font-semibold">Servers</span>
          <span className="text-xs text-ink-3">Updated every 30 seconds</span>
        </div>
        <ul className="grid sm:grid-cols-2">
          {FLEET.map(([name, line], i) => {
            const failing = i === FAILING;
            return (
              <li
                key={name}
                className="flex min-w-0 items-center gap-3 border-b border-line px-4 py-2.5 sm:odd:border-r"
              >
                <span
                  aria-hidden
                  className={`size-2 shrink-0 rounded-full ${failing ? "bg-bad" : "bg-ok"}`}
                />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-ink">{name}</p>
                  <p className={`truncate text-xs ${failing ? "text-bad" : "text-ink-3"}`}>
                    {failing ? REASON : line}
                  </p>
                </div>
              </li>
            );
          })}
        </ul>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 bg-panel-2/60 px-4 py-3 text-[13px]">
          <Icon name="mail" className="size-4 shrink-0 text-ink-3" />
          <span className="min-w-0 flex-1 text-ink-2">
            <b className="font-medium text-ink">db-primary</b>: disk above 90% · {REASON}
          </span>
          <span className="text-xs text-ink-3">1 email to on-call</span>
        </div>
      </div>
      <figcaption className="mt-3 text-center text-xs text-ink-3">Example data</figcaption>
    </figure>
  );
}

export default async function Landing() {
  const site = await instance();
  return (
    <>
      <SiteHeader />
      <main className="overflow-hidden">
        <section className="mx-auto max-w-6xl px-4 pt-20 pb-16 sm:px-6 lg:pt-28">
          <div className="mx-auto max-w-3xl text-center">
            <p className="inline-flex items-center gap-2 rounded-full border border-line bg-panel px-3 py-1 text-xs text-ink-2">
              <span aria-hidden className="size-1.5 rounded-full bg-ok" />
              Free and open source, for servers, websites and network gear
            </p>
            <h1 className="mt-6 text-4xl font-semibold tracking-tight text-balance text-ink sm:text-6xl">
              Know your servers are fine. Hear the moment they aren&apos;t.
            </h1>
            <p className="mx-auto mt-6 max-w-2xl text-lg leading-relaxed text-pretty text-ink-2">
              Sentinel checks your servers, websites and switches every 30 seconds. When something
              breaks you get one message that says exactly what failed, and another when it&apos;s
              fixed.
            </p>
            <div className="mt-8 flex flex-wrap justify-center gap-3">
              <Link
                href="/signup"
                className="inline-flex h-11 items-center gap-2 rounded-md bg-ink px-5 font-medium text-bg transition-[transform,opacity] duration-150 hover:opacity-90 active:scale-[0.98]"
              >
                Create an account
                <Icon name="arrow" className="size-4" />
              </Link>
              <a
                href={site.sourceUrl}
                className="inline-flex h-11 items-center rounded-md border border-line bg-panel px-5 font-medium text-ink shadow-card transition-colors hover:bg-panel-2"
              >
                Host it yourself
              </a>
            </div>
            <pre className="mx-auto mt-8 w-fit max-w-full overflow-x-auto rounded-lg border border-line bg-panel px-4 py-3 text-left font-mono text-[13px] leading-6 whitespace-pre text-ink-2">
              <span className="text-ink-3 select-none">$ </span>
              {`curl -fsSL ${site.downloadUrl}/install.sh \\\n    | sh -s -- --key pg_…`}
            </pre>
          </div>
          <div className="mx-auto mt-16 max-w-4xl">
            <ExampleFleet />
          </div>
        </section>

        <section id="features" className="scroll-mt-20 border-t border-line">
          <div className="mx-auto max-w-6xl px-4 py-20 sm:px-6">
            <div className="max-w-2xl">
              <h2 className="text-3xl font-semibold tracking-tight text-ink">
                Built from running a real fleet
              </h2>
              <p className="mt-3 text-ink-2">
                About 80 servers, many behind one shared IP. Every rule below exists because
                something went wrong there first.
              </p>
            </div>
            <dl className="mt-12 grid gap-x-10 gap-y-10 sm:grid-cols-2 lg:grid-cols-3">
              {FEATURES.map(([icon, title, body]) => (
                <div key={title}>
                  <dt className="flex items-center gap-2.5 font-medium text-ink">
                    <span className="grid size-8 place-items-center rounded-md border border-line bg-panel text-ink-2 shadow-card">
                      <Icon name={icon} className="size-4" />
                    </span>
                    {title}
                  </dt>
                  <dd className="mt-3 text-[15px] leading-relaxed text-ink-2">{body}</dd>
                </div>
              ))}
            </dl>
          </div>
        </section>

        <section id="open-source" className="scroll-mt-20 border-t border-line">
          <div className="mx-auto max-w-6xl px-4 py-20 sm:px-6">
            <div className="max-w-2xl">
              <h2 className="text-3xl font-semibold tracking-tight text-ink">
                Free and open source
              </h2>
              <p className="mt-3 text-ink-2">
                No plans, no limits, no card. Every feature is in the public code under the GNU AGPL
                v3.
              </p>
            </div>
            <dl className="mt-12 grid gap-x-10 gap-y-10 sm:grid-cols-3">
              {OPEN.map(([title, body]) => (
                <div key={title}>
                  <dt className="font-medium text-ink">{title}</dt>
                  <dd className="mt-3 text-[15px] leading-relaxed text-ink-2">{body}</dd>
                </div>
              ))}
            </dl>
            <a
              href={site.sourceUrl}
              className="mt-10 inline-flex items-center gap-2 font-medium text-ink underline-offset-4 hover:underline"
            >
              Read the code and the self-hosting guide
              <Icon name="arrow" className="size-4" />
            </a>
          </div>
        </section>

        <section className="border-t border-line">
          <div className="mx-auto flex max-w-6xl flex-col items-center px-4 py-20 text-center sm:px-6">
            <h2 className="text-3xl font-semibold tracking-tight text-ink">
              Your first alert in five minutes
            </h2>
            <p className="mt-3 max-w-xl text-ink-2">
              Sign up, run one command, and Sentinel starts watching with recommended rules already
              in place.
            </p>
            <Link
              href="/signup"
              className="mt-8 inline-flex h-11 items-center gap-2 rounded-md bg-ink px-5 font-medium text-bg transition-[transform,opacity] duration-150 hover:opacity-90 active:scale-[0.98]"
            >
              Create your account
              <Icon name="arrow" className="size-4" />
            </Link>
          </div>
        </section>
      </main>
      <SiteFooter />
    </>
  );
}
