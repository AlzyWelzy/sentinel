"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Badge, Button, Field, Input, Notice, Select, Table } from "@/components/ui";
import { api, errorText } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { unwrap } from "@/lib/queries";

type Page = components["schemas"]["PageOut"];
type UpdateIn = components["schemas"]["UpdateIn"];
type Kind = UpdateIn["kind"];
type State = UpdateIn["state"];

const STATES: Record<Kind, [State, string][]> = {
  incident: [
    ["investigating", "Investigating"],
    ["identified", "Identified"],
    ["monitoring", "Monitoring"],
    ["resolved", "Resolved"],
  ],
  maintenance: [
    ["scheduled", "Scheduled"],
    ["in_progress", "In progress"],
    ["completed", "Completed"],
  ],
  info: [["posted", "Posted"]],
};
const KIND_LABEL: Record<Kind, string> = {
  incident: "Incident",
  maintenance: "Maintenance",
  info: "Notice",
};
const CLOSED = new Set<State>(["resolved", "completed"]);

const textarea =
  "w-full rounded-md border border-line-2 bg-panel px-3 py-2 text-sm text-ink shadow-card focus:border-brand focus:ring-3 focus:ring-brand/15 focus:outline-none";

// datetime-local gives local time without a zone; the API wants ISO.
function fromLocal(v: string) {
  return v ? new Date(v).toISOString() : null;
}

function tone(u: { kind: Kind; state: State }) {
  if (CLOSED.has(u.state)) return "ok" as const;
  if (u.kind === "incident") return "bad" as const;
  if (u.kind === "maintenance") return "brand" as const;
  return "idle" as const;
}

/** Announcements on the public page (incidents, maintenance, notices), and
 * the visitors who get them by email. */
export function PageUpdates({ page, editable }: { page: Page; editable: boolean }) {
  const qc = useQueryClient();
  const path = { params: { path: { page_id: page.id } } };
  const updates = useQuery({
    queryKey: ["status-updates", page.id],
    queryFn: async () => unwrap(await api.GET("/v1/status-pages/{page_id}/updates", path)),
  });
  const subscribers = useQuery({
    queryKey: ["status-subscribers", page.id],
    queryFn: async () => unwrap(await api.GET("/v1/status-pages/{page_id}/subscribers", path)),
    enabled: page.allow_subscriptions || page.subscribers + page.subscribers_pending > 0,
  });
  const [kind, setKind] = useState<Kind>("incident");
  const [state, setState] = useState<State>("investigating");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [starts, setStarts] = useState("");
  const [ends, setEnds] = useState("");
  const [notify, setNotify] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = () => {
    setError(null);
    qc.invalidateQueries({ queryKey: ["status-updates", page.id] });
    qc.invalidateQueries({ queryKey: ["status-subscribers", page.id] });
    qc.invalidateQueries({ queryKey: ["status-pages"] });
  };
  const post = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/v1/status-pages/{page_id}/updates", {
          params: { path: { page_id: page.id }, query: { notify } },
          body: {
            kind,
            state,
            title,
            body,
            starts_at: fromLocal(starts),
            ends_at: fromLocal(ends),
          },
        }),
      ),
    onSuccess: () => {
      setTitle("");
      setBody("");
      setStarts("");
      setEnds("");
      refresh();
    },
    onError: (e) => setError(errorText(e)),
  });
  const move = useMutation({
    mutationFn: async ({ u, next }: { u: components["schemas"]["UpdateOut"]; next: State }) =>
      unwrap(
        await api.PUT("/v1/status-pages/{page_id}/updates/{update_id}", {
          params: { path: { page_id: page.id, update_id: u.id }, query: { notify } },
          body: {
            kind: u.kind,
            state: next,
            title: u.title,
            body: u.body,
            starts_at: u.starts_at,
            ends_at: u.ends_at,
          },
        }),
      ),
    onSuccess: refresh,
    onError: (e) => setError(errorText(e)),
  });
  const remove = useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.DELETE("/v1/status-pages/{page_id}/updates/{update_id}", {
          params: { path: { page_id: page.id, update_id: id } },
        }),
      ),
    onSuccess: refresh,
  });
  const allow = useMutation({
    mutationFn: async (on: boolean) =>
      unwrap(
        await api.PUT("/v1/status-pages/{page_id}", {
          ...path,
          body: {
            slug: page.slug,
            title: page.title,
            description: page.description,
            show_values: page.show_values,
            published: page.published,
            allow_subscriptions: on,
            items: page.items.map((i) => ({
              label: i.label,
              host_id: i.host_id ?? null,
              check_id: i.check_id ?? null,
            })),
          },
        }),
      ),
    onSuccess: refresh,
    onError: (e) => setError(errorText(e)),
  });
  const drop = useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.DELETE("/v1/status-pages/{page_id}/subscribers/{subscriber_id}", {
          params: { path: { page_id: page.id, subscriber_id: id } },
        }),
      ),
    onSuccess: refresh,
  });

  return (
    <div className="grid gap-8 py-2 lg:grid-cols-2">
      <div className="space-y-4">
        <p className="text-sm font-medium">Updates</p>
        {editable && (
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              post.mutate();
            }}
          >
            <div className="grid grid-cols-2 gap-3">
              <Field label="Kind">
                <Select
                  value={kind}
                  onChange={(e) => {
                    const k = e.target.value as Kind;
                    setKind(k);
                    setState(STATES[k][0]?.[0] ?? "posted");
                  }}
                >
                  {(Object.keys(STATES) as Kind[]).map((k) => (
                    <option key={k} value={k}>
                      {KIND_LABEL[k]}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="State">
                <Select value={state} onChange={(e) => setState(e.target.value as State)}>
                  {STATES[kind].map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            <Field label="Title">
              <Input
                required
                maxLength={200}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder={kind === "maintenance" ? "Database upgrade" : "Checkout errors"}
              />
            </Field>
            <Field label="Message" hint="Shown on the page and in the email. Optional.">
              <textarea
                rows={3}
                maxLength={5000}
                value={body}
                onChange={(e) => setBody(e.target.value)}
                className={textarea}
              />
            </Field>
            {kind === "maintenance" && (
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label="Starts">
                  <Input
                    type="datetime-local"
                    required
                    value={starts}
                    onChange={(e) => setStarts(e.target.value)}
                  />
                </Field>
                <Field label="Ends">
                  <Input
                    type="datetime-local"
                    required
                    value={ends}
                    onChange={(e) => setEnds(e.target.value)}
                  />
                </Field>
              </div>
            )}
            {page.allow_subscriptions && (
              <label className="flex items-center gap-2 text-sm text-ink-2">
                <input
                  type="checkbox"
                  checked={notify}
                  onChange={(e) => setNotify(e.target.checked)}
                />
                Email subscribers ({page.subscribers}) when posting or changing the state
              </label>
            )}
            {error && <Notice tone="bad">{error}</Notice>}
            <Button type="submit" variant="primary" loading={post.isPending}>
              Post update
            </Button>
          </form>
        )}
        {updates.data && updates.data.length > 0 ? (
          <ul className="divide-y divide-line rounded-lg border border-line">
            {updates.data.map((u) => (
              <li key={u.id} className="space-y-2 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={tone(u)}>
                    {KIND_LABEL[u.kind]} · {STATES[u.kind].find(([v]) => v === u.state)?.[1]}
                  </Badge>
                  <span className="min-w-0 flex-1 truncate font-medium">{u.title}</span>
                </div>
                {u.body && <p className="text-sm whitespace-pre-wrap text-ink-2">{u.body}</p>}
                <p className="text-xs text-ink-3">
                  Updated {new Date(u.updated_at).toLocaleString()}
                </p>
                {editable && (
                  <div className="flex flex-wrap gap-1">
                    {STATES[u.kind]
                      .filter(([v]) => v !== u.state)
                      .map(([v, l]) => (
                        <Button
                          key={v}
                          variant="ghost"
                          loading={move.isPending && move.variables?.next === v}
                          onClick={() => move.mutate({ u, next: v })}
                        >
                          {l}
                        </Button>
                      ))}
                    <Button
                      variant="ghost"
                      onClick={() => confirm(`Delete "${u.title}"?`) && remove.mutate(u.id)}
                    >
                      Delete
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-ink-3">Nothing posted yet.</p>
        )}
      </div>

      <div className="space-y-4">
        <p className="text-sm font-medium">Email subscriptions</p>
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-1"
            disabled={!editable || allow.isPending}
            checked={page.allow_subscriptions}
            onChange={(e) => allow.mutate(e.target.checked)}
          />
          <span>
            Let visitors subscribe to updates
            <span className="block text-xs text-ink-3">
              The page shows a form. Each address confirms by email before anything else is sent,
              and every email has an unsubscribe link.
            </span>
          </span>
        </label>
        <p className="text-sm text-ink-2">
          {page.subscribers} subscribed
          {page.subscribers_pending > 0 && `, ${page.subscribers_pending} waiting to confirm`}
        </p>
        {subscribers.data && subscribers.data.length > 0 && (
          <div className="max-h-72 overflow-y-auto rounded-lg border border-line">
            <Table>
              <thead>
                <tr>
                  <th>Email</th>
                  <th>State</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {subscribers.data.map((s) => (
                  <tr key={s.id}>
                    <td className="max-w-0 truncate">{s.email}</td>
                    <td>
                      {s.confirmed ? <Badge tone="ok">Subscribed</Badge> : <Badge>Waiting</Badge>}
                    </td>
                    <td className="text-right">
                      {editable && (
                        <Button
                          variant="ghost"
                          onClick={() => confirm(`Remove ${s.email}?`) && drop.mutate(s.id)}
                        >
                          Remove
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
          </div>
        )}
      </div>
    </div>
  );
}
