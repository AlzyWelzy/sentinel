"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";

import { Button, Field, Input, Loading, Notice } from "@/components/ui";
import { errorCode, errorText, setSession } from "@/lib/api/client";
import { completeSignIn, oauthErrorText } from "@/lib/oauth";

function safe(next: string): string {
  return next.startsWith("/") && !next.startsWith("//") ? next : "/overview";
}

/** Where a provider sign-in lands: it finishes here, asking for the
 * two-factor code when the account has one. */
function Finish() {
  const params = useSearchParams();
  const router = useRouter();
  const failed = params.get("error");
  const [error, setError] = useState<string | null>(
    failed ? oauthErrorText(failed, params.get("provider")) : null,
  );
  const [needCode, setNeedCode] = useState(false);
  const [recovery, setRecovery] = useState(false);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const once = useRef(false);

  const finish = useCallback(
    async (totp: string | null) => {
      setBusy(true);
      const { data, error } = await completeSignIn(totp);
      setBusy(false);
      if (data) {
        setSession(data);
        router.replace(safe(data.next));
        return;
      }
      const c = errorCode(error);
      if (c === "totp_required") setNeedCode(true);
      else if (c === "totp_invalid") setError(errorText(error));
      else {
        setNeedCode(false);
        setError(errorText(error, "Couldn't sign you in"));
      }
    },
    [router],
  );

  useEffect(() => {
    if (failed || once.current) return;
    once.current = true; // completing is single use; Strict Mode mounts twice
    void finish(null);
  }, [failed, finish]);

  if (needCode) {
    return (
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          setError(null);
          void finish(code);
        }}
      >
        <div>
          <h1 className="text-lg font-semibold">Two-factor sign-in</h1>
          <p className="mt-1 text-sm text-ink-2">One more step to finish signing in.</p>
        </div>
        {error && <Notice tone="bad">{error}</Notice>}
        <Field
          label={recovery ? "Recovery code" : "Authentication code"}
          hint={
            recovery
              ? "One of the codes you saved when you turned on two-factor. Each works once."
              : "The 6-digit code from your authenticator app."
          }
        >
          <Input
            inputMode={recovery ? "text" : "numeric"}
            autoComplete="one-time-code"
            autoFocus
            required
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
        </Field>
        <button
          type="button"
          className="text-sm text-ink-2 underline-offset-4 hover:underline"
          onClick={() => {
            setRecovery(!recovery);
            setCode("");
          }}
        >
          {recovery ? "Use the authenticator app" : "Lost your phone? Use a recovery code"}
        </button>
        <Button type="submit" variant="primary" loading={busy} className="w-full">
          Verify
        </Button>
      </form>
    );
  }
  if (error)
    return (
      <div className="space-y-3">
        <Notice tone="bad">{error}</Notice>
        <Link href="/login" className="text-sm font-medium text-brand">
          Back to sign in
        </Link>
      </div>
    );
  return <Loading label="Signing you in" />;
}

export default function OAuthPage() {
  return (
    <Suspense>
      <Finish />
    </Suspense>
  );
}
