"use client";

import Link from "next/link";

import { useSession } from "@/lib/session";

/** "Open dashboard" when signed in, sign-in links otherwise. */
export function SiteAccountLink() {
  const { status } = useSession();
  if (status === "signed-in")
    return (
      <Link
        href="/overview"
        className="rounded-md bg-ink px-3.5 py-1.5 font-medium text-bg transition-[transform,opacity] duration-150 hover:opacity-90 active:scale-[0.98]"
      >
        Open dashboard
      </Link>
    );
  return (
    <>
      <Link href="/login" className="rounded-md px-3 py-1.5 text-ink-2 transition hover:text-ink">
        Sign in
      </Link>
      <Link
        href="/signup"
        className="rounded-md bg-ink px-3.5 py-1.5 font-medium text-bg transition-[transform,opacity] duration-150 hover:opacity-90 active:scale-[0.98]"
      >
        Start free
      </Link>
    </>
  );
}
