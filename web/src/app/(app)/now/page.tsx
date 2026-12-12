"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { cx, ErrorState, Loading } from "@/components/ui";
import { api, errorText } from "@/lib/api/client";
import { ago } from "@/lib/format";
import { unwrap, useIncidents, useOverview } from "@/lib/queries";
import { orgName, useMe } from "@/lib/session";

/** The state of everything at a glance, sized for a phone: what the app
 * opens to from its "Now" shortcut, and what to glance at on call. */
export default function NowPage() {
  const me = useMe();
  const overview = useOverview();
  const incidents = useIncidents("open");
  const oncall = useQuery({
    queryKey: ["oncall"],
    refetchInterval: 60_000,
    queryFn: async () => unwrap(await api.GET("/v1/oncall/schedules")),
  });

  if (overview.isLoading || incidents.isLoading) return <Loading />;
  const failed = overview.error ?? incidents.error;
  if (failed) return <ErrorState message={errorText(failed)} retry={() => overview.refetch()} />;

  const counts = (overview.data?.counts ?? {}) as Record<string, number>;
  const open = incidents.data ?? [];
  const down = (counts.down ?? 0) + (counts.critical ?? 0);
  const critical = open.filter((i) => i.severity === "critical").length;
  const tone = critical || down ? "bad" : open.length ? "warn" : "ok";
  const headline = open.length
    ? `${open.length} open ${open.length === 1 ? "incident" : "incidents"}`
    : "All clear";
  const detail = open.length
    ? [
        critical && `${critical} critical`,
        open.filter((i) => !i.acknowledged_at).length &&
          `${open.filter((i) => !i.acknowledged_at).length} not acknowledged`,
      ]
        .filter(Boolean)
        .join(" · ") || "All acknowledged"
    : "Nothing needs attention.";
  const rotations = (oncall.data ?? []).filter((s) => s.on_call);
  const updated = Math.max(overview.dataUpdatedAt, incidents.dataUpdatedAt);

  return (
    <div className="mx-auto max-w-md space-y-4 pb-8">
      <p className="text-sm text-ink-3">{me.data ? orgName(me.data) : ""}</p>

      <section
        aria-live="polite"
        className="rounded-xl border border-line bg-panel p-6 text-center shadow-card"
      >
        <span
          aria-hidden
          className={cx(
            "mx-auto block size-4 rounded-full",
            tone === "ok" ? "bg-ok" : tone === "warn" ? "bg-warn" : "bg-bad",
          )}
        />
        <h1 className="mt-4 text-3xl font-semibold tracking-tight">{headline}</h1>
        <p className="mt-1 text-ink-2">{detail}</p>
      </section>

      <div className="grid grid-cols-2 gap-4">
        <Link
          href="/servers?status=down"
          className="rounded-xl border border-line bg-panel p-4 shadow-card transition-colors hover:bg-panel-2"
        >
          <p className="text-sm text-ink-3">Servers down</p>
          <p className={cx("mt-1 text-2xl font-semibold tabular", down > 0 && "text-bad")}>
            {down}
          </p>
        </Link>
        <Link
          href="/servers"
          className="rounded-xl border border-line bg-panel p-4 shadow-card transition-colors hover:bg-panel-2"
        >
          <p className="text-sm text-ink-3">Servers up</p>
          <p className="mt-1 text-2xl font-semibold tabular">{counts.up ?? 0}</p>
        </Link>
      </div>

      {open.length > 0 && (
        <section className="overflow-hidden rounded-xl border border-line bg-panel shadow-card">
          <ul className="divide-y divide-line">
            {open.slice(0, 6).map((i) => (
              <li key={i.id}>
                <Link
                  href={`/incidents/${i.id}`}
                  className="flex items-start gap-3 px-4 py-3 transition-colors hover:bg-panel-2/60"
                >
                  <span
                    aria-hidden
                    className={cx(
                      "mt-1.5 size-2 shrink-0 rounded-full",
                      i.severity === "critical"
                        ? "bg-bad"
                        : i.severity === "warning"
                          ? "bg-warn"
                          : "bg-brand",
                    )}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block font-medium">{i.summary}</span>
                    <span className="block text-xs text-ink-3">
                      {ago(Date.parse(i.opened_at) / 1000)}
                      {i.acknowledged_at ? " · acknowledged" : ""}
                    </span>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
          {open.length > 6 && (
            <Link
              href="/incidents"
              className="block border-t border-line px-4 py-2.5 text-sm text-ink-2 hover:text-ink"
            >
              All {open.length} incidents
            </Link>
          )}
        </section>
      )}

      {rotations.length > 0 && (
        <section className="rounded-xl border border-line bg-panel p-4 shadow-card">
          <p className="text-sm text-ink-3">On call now</p>
          <ul className="mt-2 space-y-1.5">
            {rotations.map((s) => (
              <li key={s.id} className="flex items-baseline justify-between gap-3">
                <span className="font-medium">
                  {(s.on_call as { name?: string } | null)?.name ?? "Nobody"}
                </span>
                <span className="truncate text-sm text-ink-3">{s.name}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <p className="text-center text-xs text-ink-3">
        Updated {new Date(updated).toLocaleTimeString()} · refreshes every 30 seconds
      </p>
    </div>
  );
}
