import Link from "next/link";

import { Logo } from "@/components/icons";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-screen flex-col">
      <header className="px-4 py-5 sm:px-8">
        <Link href="/" className="inline-flex items-center gap-2">
          <Logo className="size-6" />
          <span className="text-[15px] font-semibold tracking-tight">Sentinel</span>
        </Link>
      </header>
      <main className="flex flex-1 items-start justify-center px-4 pt-[8vh] pb-16 sm:px-8">
        <div className="w-full max-w-sm [&_h1]:text-2xl [&_h1]:font-semibold [&_h1]:tracking-tight">
          {children}
        </div>
      </main>
      <footer className="flex justify-center gap-5 px-4 py-6 text-xs text-ink-3">
        <Link href="/help" className="hover:text-ink">
          Guide
        </Link>
        {/* AGPL: people using this copy can get its source (SOURCE_URL) */}
        <a href="/source" className="hover:text-ink">
          Source code
        </a>
        <Link href="/privacy" className="hover:text-ink">
          Privacy
        </Link>
        <Link href="/terms" className="hover:text-ink">
          Terms
        </Link>
      </footer>
    </div>
  );
}
