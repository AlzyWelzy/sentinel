"use client";

import { useState } from "react";

/** A command or secret in a small terminal window, with a copy button. */
export function CopyBlock({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="overflow-hidden rounded-lg border border-zinc-800 bg-zinc-950 text-zinc-100 dark:border-line dark:bg-panel-2 dark:text-ink">
      <div className="flex items-center gap-1.5 border-b border-white/10 px-3 py-1.5 dark:border-line">
        <span className="text-xs font-medium text-zinc-400 dark:text-ink-3">Command</span>
        <button
          type="button"
          onClick={async () => {
            await navigator.clipboard.writeText(text);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          }}
          className="ml-auto rounded-md px-2 py-0.5 text-xs font-medium text-zinc-300 transition-[transform,background-color,color] duration-150 hover:bg-white/10 hover:text-white active:scale-[0.97] dark:text-ink-2 dark:hover:bg-panel dark:hover:text-ink"
        >
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="overflow-x-auto p-4 font-mono text-xs leading-relaxed">{text}</pre>
    </div>
  );
}
