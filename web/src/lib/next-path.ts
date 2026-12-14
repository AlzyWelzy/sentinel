/** A path on this site to open after signing in, or the fallback. Never
 * another origin: //evil and /\evil are, and so is /<tab>/evil, because
 * browsers drop tabs and newlines from URLs (the API's oauth.safe_next). */
export function safeNext(next: string | null | undefined, fallback = "/overview"): string {
  if (
    !next ||
    !next.startsWith("/") ||
    next.startsWith("//") ||
    next.includes("\\") ||
    /[\u0000-\u001f\u007f]/.test(next)
  )
    return fallback;
  return next;
}
