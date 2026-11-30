import Link from "next/link";

import { Icon, Logo } from "@/components/icons";

export default function NotFound() {
  return (
    <main className="grid min-h-screen place-items-center px-4">
      <div className="text-center">
        <Link href="/" className="inline-flex items-center gap-2">
          <Logo className="size-7" />
          <span className="text-base font-semibold tracking-tight">Sentinel</span>
        </Link>
        <p className="mt-12 text-sm font-medium text-ink-3">404</p>
        <h1 className="mt-2 text-3xl font-semibold tracking-tight">This page isn&apos;t here</h1>
        <p className="mx-auto mt-3 max-w-sm text-ink-2">
          The address may be mistyped, or the page was moved or removed.
        </p>
        <div className="mt-8 flex justify-center gap-3">
          <Link
            href="/overview"
            className="inline-flex h-10 items-center gap-2 rounded-md bg-ink px-4 text-sm font-medium text-bg transition-[transform,opacity] duration-150 hover:opacity-90 active:scale-[0.98]"
          >
            Open dashboard
            <Icon name="arrow" className="size-4" />
          </Link>
          <Link
            href="/"
            className="inline-flex h-10 items-center rounded-md border border-line bg-panel px-4 text-sm font-medium shadow-card hover:bg-panel-2"
          >
            Home
          </Link>
        </div>
      </div>
    </main>
  );
}
