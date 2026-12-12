"use client";

import { useState } from "react";

/** The email form on a public status page. The API sends a confirmation
 * link first; nothing else goes out until it's followed. */
export function Subscribe({ slug }: { slug: string }) {
  const [email, setEmail] = useState("");
  const [state, setState] = useState<"idle" | "busy" | "done" | "error">("idle");
  const [message, setMessage] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setState("busy");
    try {
      const r = await fetch(`/api/public/status/${encodeURIComponent(slug)}/subscribe`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email }),
      });
      const data = (await r.json().catch(() => ({}))) as { detail?: unknown };
      if (!r.ok) {
        setState("error");
        setMessage(
          typeof data.detail === "string" ? data.detail : "That didn't work. Try again later.",
        );
        return;
      }
      setState("done");
      setMessage(typeof data.detail === "string" ? data.detail : "Check your inbox to confirm.");
    } catch {
      setState("error");
      setMessage("That didn't work. Try again later.");
    }
  }

  if (state === "done") {
    return (
      <p role="status" className="text-sm text-ink-2">
        {message}
      </p>
    );
  }
  return (
    <form onSubmit={submit} className="flex flex-col gap-2 sm:flex-row">
      <label htmlFor="subscribe-email" className="sr-only">
        Email address
      </label>
      <input
        id="subscribe-email"
        type="email"
        required
        autoComplete="email"
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        placeholder="you@example.com"
        className="h-9 w-full min-w-0 rounded-md border border-line-2 bg-panel px-3 text-sm text-ink shadow-card placeholder:text-ink-3 sm:flex-1 focus:border-brand focus:ring-3 focus:ring-brand/15 focus:outline-none"
      />
      <button
        type="submit"
        disabled={state === "busy"}
        className="h-9 rounded-md bg-ink px-4 text-sm font-medium text-bg transition-[transform,opacity] duration-150 hover:opacity-90 active:scale-[0.98] disabled:opacity-60"
      >
        Subscribe
      </button>
      {state === "error" && (
        <p role="alert" className="text-sm text-bad sm:basis-full">
          {message}
        </p>
      )}
    </form>
  );
}
